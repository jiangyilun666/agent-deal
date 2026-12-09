"""The ten event payloads.

Every payload is a frozen dataclass with its own validation, a strict
``from_dict`` (unknown or missing fields are rejected, not defaulted) and a
``to_dict`` that produces canonical-JSON-safe primitives only.

Money is always inline (``Amount``), never a reference to a ledger: replay must
be able to compute every number from the event stream alone.  Timestamps are
``datetime`` in the model and ``YYYY-MM-DDTHH:MM:SS.ffffffZ`` on the wire.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, ClassVar

from agent_deal.canonical import strict_mapping
from agent_deal.hashing import is_hex_digest
from agent_deal.models.actors import Actor
from agent_deal.models.enums import ArbitrationAction, Role
from agent_deal.models.money import MAX_SELLER_BPS, Amount
from agent_deal.models.state import (
    ArtifactRef,
    PolicyRef,
    TradeTerms,
    format_event_time,
    parse_event_time,
)

__all__ = [
    "ArbitrationDecided",
    "DeliverySubmitted",
    "DisputeOpened",
    "EscrowFunded",
    "EvidenceAttached",
    "PayloadBase",
    "SecurityViolation",
    "SettlementReleased",
    "CommandCompensated",
    "TradeCancelled",
    "TradeProposed",
    "VerificationFailed",
    "VerificationPassed",
]

CANCEL_TRIGGERS = frozenset({"buyer", "mutual", "timeout"})
SETTLE_TRIGGERS = frozenset({"verification", "timeout"})
ARBITRATION_TRIGGERS = frozenset({"arbiter", "timeout"})


class PayloadBase:
    """Marker base class: every payload has an ``EVENT_TYPE`` and a wire form."""

    EVENT_TYPE: ClassVar[str]

    def to_dict(self) -> dict[str, Any]:
        raise NotImplementedError

    @classmethod
    def from_dict(cls, data: object) -> PayloadBase:
        raise NotImplementedError


# --- decoding helpers -----------------------------------------------------


def _bad(field_name: str, reason: str) -> ValueError:
    """Field-level problems are ``ValueError``: the shape is right, a value is not."""
    return ValueError(f"{reason}:{field_name}")


def _as_int(value: object, field_name: str, *, minimum: int = 0, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"expected_int:{field_name}")
    if value < minimum:
        raise _bad(field_name, "below_minimum")
    if maximum is not None and value > maximum:
        raise _bad(field_name, "above_maximum")
    return value


def _as_str(
    value: object, field_name: str, *, max_len: int = 4000, allow_empty: bool = False
) -> str:
    if not isinstance(value, str):
        raise TypeError(f"expected_str:{field_name}")
    if not allow_empty and not value.strip():
        raise _bad(field_name, "empty")
    if len(value) > max_len:
        raise _bad(field_name, "too_long")
    return value


def _as_opt_str(value: object, field_name: str, *, max_len: int = 4000) -> str | None:
    if value is None:
        return None
    return _as_str(value, field_name, max_len=max_len, allow_empty=True)


def _as_aware(value: object, field_name: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"expected_timestamp:{field_name}")
    if value.tzinfo is None or value.utcoffset() is None:
        raise _bad(field_name, "naive_timestamp")
    return value.astimezone(UTC)


def _as_timestamp(value: object, field_name: str) -> datetime:
    """Accept the wire form (str) or an already-parsed datetime."""
    if isinstance(value, datetime):
        return _as_aware(value, field_name)
    if isinstance(value, str):
        try:
            return parse_event_time(value)
        except ValueError as exc:
            raise _bad(field_name, "bad_timestamp") from exc
    raise TypeError(f"expected_timestamp:{field_name}")


def _as_sha256(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"expected_str:{field_name}")
    if not is_hex_digest(value):
        raise _bad(field_name, "expected_sha256")
    return value


def _as_refs(value: object, field_name: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise TypeError(f"expected_list:{field_name}")
    refs: list[str] = []
    for item in value:
        refs.append(_as_str(item, field_name, max_len=128))
    return tuple(refs)


def _as_mapping(value: object, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"expected_mapping:{field_name}")
    for key in value:
        if not isinstance(key, str):
            raise TypeError(f"non_string_key:{field_name}")
    return MappingProxyType(dict(value))


def _as_artifacts(value: object) -> tuple[ArtifactRef, ...]:
    if not isinstance(value, (list, tuple)):
        raise TypeError("expected_list:artifacts")
    if not value:
        raise ValueError("empty:artifacts")
    artifacts = tuple(ArtifactRef.from_dict(item) for item in value)
    return artifacts


def _as_role_str(value: object, field_name: str, allowed: frozenset[str]) -> str:
    if not isinstance(value, str):
        raise TypeError(f"expected_str:{field_name}")
    if value not in allowed:
        raise _bad(field_name, "unsupported_value")
    return value


def _decoded(data: object, expected: frozenset[str], where: str) -> Mapping[str, Any]:
    return strict_mapping(data, expected, where)


# --- E01 TradeProposed ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class TradeProposed(PayloadBase):
    """The deal is born: parties, price and every policy reference."""

    EVENT_TYPE: ClassVar[str] = "TradeProposed"

    buyer: Actor
    seller: Actor
    terms: TradeTerms

    def __post_init__(self) -> None:
        if not isinstance(self.buyer, Actor) or not isinstance(self.seller, Actor):
            raise TypeError("TradeProposed requires Actor buyer and seller")
        if self.buyer.role is not Role.BUYER:
            raise ValueError("TradeProposed.buyer must carry role BUYER")
        if self.seller.role is not Role.SELLER:
            raise ValueError("TradeProposed.seller must carry role SELLER")
        if self.buyer.agent_id == self.seller.agent_id:
            raise ValueError("TradeProposed buyer and seller must be different agents")
        if not isinstance(self.terms, TradeTerms):
            raise TypeError("TradeProposed.terms must be TradeTerms")

    def to_dict(self) -> dict[str, Any]:
        return {
            "buyer": self.buyer.to_dict(),
            "seller": self.seller.to_dict(),
            "terms": self.terms.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: object) -> TradeProposed:
        mapping = _decoded(data, frozenset({"buyer", "seller", "terms"}), "$payload.TradeProposed")
        return cls(
            buyer=Actor.from_dict(mapping["buyer"]),
            seller=Actor.from_dict(mapping["seller"]),
            terms=TradeTerms.from_dict(mapping["terms"]),
        )


# --- E02 EscrowFunded -----------------------------------------------------


@dataclass(frozen=True, slots=True)
class EscrowFunded(PayloadBase):
    """The buyer locked ``amount`` in escrow (mock ledger in this project)."""

    EVENT_TYPE: ClassVar[str] = "EscrowFunded"

    amount: Amount
    ledger_ref: str
    reserved_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Amount):
            raise TypeError("EscrowFunded.amount must be Amount")
        _as_str(self.ledger_ref, "ledger_ref", max_len=128)
        _as_aware(self.reserved_at, "reserved_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "amount": self.amount.to_dict(),
            "ledger_ref": self.ledger_ref,
            "reserved_at": format_event_time(self.reserved_at),
        }

    @classmethod
    def from_dict(cls, data: object) -> EscrowFunded:
        mapping = _decoded(
            data, frozenset({"amount", "ledger_ref", "reserved_at"}), "$payload.EscrowFunded"
        )
        return cls(
            amount=Amount.from_dict(mapping["amount"]),
            ledger_ref=_as_str(mapping["ledger_ref"], "ledger_ref", max_len=128),
            reserved_at=_as_timestamp(mapping["reserved_at"], "reserved_at"),
        )


# --- E03 TradeCancelled ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class TradeCancelled(PayloadBase):
    """The deal is off; ``refund`` says how much went back to the buyer."""

    EVENT_TYPE: ClassVar[str] = "TradeCancelled"

    reason: str
    trigger: str
    refund: Amount
    ledger_ref: str
    consent: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        _as_str(self.reason, "reason", max_len=2000)
        _as_role_str(self.trigger, "trigger", CANCEL_TRIGGERS)
        if not isinstance(self.refund, Amount):
            raise TypeError("TradeCancelled.refund must be Amount")
        _as_str(self.ledger_ref, "ledger_ref", max_len=128, allow_empty=True)
        if self.trigger == "mutual":
            if self.consent is None or len(self.consent) != 2:
                raise ValueError("mutual cancellation requires consent with exactly two agents")
            if len(set(self.consent)) != 2:
                raise ValueError("mutual cancellation consent must name two distinct agents")
        elif self.consent is not None:
            raise ValueError("consent is only meaningful for trigger='mutual'")

    def to_dict(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "trigger": self.trigger,
            "refund": self.refund.to_dict(),
            "ledger_ref": self.ledger_ref,
            "consent": None if self.consent is None else list(self.consent),
        }

    @classmethod
    def from_dict(cls, data: object) -> TradeCancelled:
        mapping = _decoded(
            data,
            frozenset({"reason", "trigger", "refund", "ledger_ref", "consent"}),
            "$payload.TradeCancelled",
        )
        consent_raw = mapping["consent"]
        if consent_raw is not None and not isinstance(consent_raw, (list, tuple)):
            raise TypeError("expected_list:consent")
        return cls(
            reason=_as_str(mapping["reason"], "reason", max_len=2000),
            trigger=_as_role_str(mapping["trigger"], "trigger", CANCEL_TRIGGERS),
            refund=Amount.from_dict(mapping["refund"]),
            ledger_ref=_as_str(mapping["ledger_ref"], "ledger_ref", max_len=128, allow_empty=True),
            consent=None if consent_raw is None else _as_refs(consent_raw, "consent"),
        )


# --- E04 DeliverySubmitted ------------------------------------------------


@dataclass(frozen=True, slots=True)
class DeliverySubmitted(PayloadBase):
    """The seller handed something over: artifacts by hash, plus evidence refs."""

    EVENT_TYPE: ClassVar[str] = "DeliverySubmitted"

    delivery_id: str
    summary: str
    artifacts: tuple[ArtifactRef, ...]
    manifest_sha256: str
    evidence_refs: tuple[str, ...]
    submitted_at: datetime
    commit: str | None = None

    def __post_init__(self) -> None:
        _as_str(self.delivery_id, "delivery_id", max_len=128)
        _as_str(self.summary, "summary", max_len=2000, allow_empty=True)
        if not isinstance(self.artifacts, tuple) or not self.artifacts:
            raise ValueError("delivery must carry at least one artifact")
        for artifact in self.artifacts:
            if not isinstance(artifact, ArtifactRef):
                raise TypeError("delivery artifacts must be ArtifactRef")
        _as_sha256(self.manifest_sha256, "manifest_sha256")
        _as_refs(self.evidence_refs, "evidence_refs")
        _as_aware(self.submitted_at, "submitted_at")
        if self.commit is not None:
            _as_str(self.commit, "commit", max_len=128)

    def to_dict(self) -> dict[str, Any]:
        return {
            "delivery_id": self.delivery_id,
            "commit": self.commit,
            "summary": self.summary,
            "artifacts": [artifact.to_dict() for artifact in self.artifacts],
            "manifest_sha256": self.manifest_sha256,
            "evidence_refs": list(self.evidence_refs),
            "submitted_at": format_event_time(self.submitted_at),
        }

    @classmethod
    def from_dict(cls, data: object) -> DeliverySubmitted:
        mapping = _decoded(
            data,
            frozenset(
                {
                    "delivery_id",
                    "commit",
                    "summary",
                    "artifacts",
                    "manifest_sha256",
                    "evidence_refs",
                    "submitted_at",
                }
            ),
            "$payload.DeliverySubmitted",
        )
        return cls(
            delivery_id=_as_str(mapping["delivery_id"], "delivery_id", max_len=128),
            commit=_as_opt_str(mapping["commit"], "commit", max_len=128),
            summary=_as_str(mapping["summary"], "summary", max_len=2000, allow_empty=True),
            artifacts=_as_artifacts(mapping["artifacts"]),
            manifest_sha256=_as_sha256(mapping["manifest_sha256"], "manifest_sha256"),
            evidence_refs=_as_refs(mapping["evidence_refs"], "evidence_refs"),
            submitted_at=_as_timestamp(mapping["submitted_at"], "submitted_at"),
        )


# --- E05 VerificationPassed -----------------------------------------------


@dataclass(frozen=True, slots=True)
class VerificationPassed(PayloadBase):
    """A predicate said yes. Which predicate, at which version, is in the event."""

    EVENT_TYPE: ClassVar[str] = "VerificationPassed"

    predicate: PolicyRef
    evidence_refs: tuple[str, ...]
    duration_ms: int
    verified_at: datetime
    reason: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.predicate, PolicyRef):
            raise TypeError("VerificationPassed.predicate must be PolicyRef")
        _as_refs(self.evidence_refs, "evidence_refs")
        _as_int(self.duration_ms, "duration_ms")
        _as_aware(self.verified_at, "verified_at")
        _as_opt_str(self.reason, "reason", max_len=2000)
        object.__setattr__(self, "metadata", _as_mapping(self.metadata, "metadata"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "predicate": self.predicate.to_dict(),
            "reason": self.reason,
            "evidence_refs": list(self.evidence_refs),
            "metadata": dict(self.metadata),
            "duration_ms": self.duration_ms,
            "verified_at": format_event_time(self.verified_at),
        }

    @classmethod
    def from_dict(cls, data: object) -> VerificationPassed:
        mapping = _decoded(
            data,
            frozenset(
                {
                    "predicate",
                    "reason",
                    "evidence_refs",
                    "metadata",
                    "duration_ms",
                    "verified_at",
                }
            ),
            "$payload.VerificationPassed",
        )
        return cls(
            predicate=PolicyRef.from_dict(mapping["predicate"]),
            reason=_as_opt_str(mapping["reason"], "reason", max_len=2000),
            evidence_refs=_as_refs(mapping["evidence_refs"], "evidence_refs"),
            metadata=_as_mapping(mapping["metadata"], "metadata"),
            duration_ms=_as_int(mapping["duration_ms"], "duration_ms"),
            verified_at=_as_timestamp(mapping["verified_at"], "verified_at"),
        )


# --- E06 VerificationFailed -----------------------------------------------


@dataclass(frozen=True, slots=True)
class VerificationFailed(PayloadBase):
    """A predicate said no -- or never answered before the deadline.

    The failure opens the dispute, so the payload carries the dispute id and its
    deadline: the buyer does not have to file a second command for that.
    """

    EVENT_TYPE: ClassVar[str] = "VerificationFailed"

    predicate: PolicyRef
    reason: str
    evidence_refs: tuple[str, ...]
    duration_ms: int
    dispute_id: str
    opened_at: datetime
    deadline: datetime
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.predicate, PolicyRef):
            raise TypeError("VerificationFailed.predicate must be PolicyRef")
        _as_str(self.reason, "reason", max_len=2000)
        _as_refs(self.evidence_refs, "evidence_refs")
        _as_int(self.duration_ms, "duration_ms")
        _as_str(self.dispute_id, "dispute_id", max_len=128)
        opened = _as_aware(self.opened_at, "opened_at")
        deadline = _as_aware(self.deadline, "deadline")
        if deadline <= opened:
            raise ValueError("dispute deadline must be after opened_at")
        object.__setattr__(self, "metadata", _as_mapping(self.metadata, "metadata"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "predicate": self.predicate.to_dict(),
            "reason": self.reason,
            "evidence_refs": list(self.evidence_refs),
            "metadata": dict(self.metadata),
            "duration_ms": self.duration_ms,
            "dispute_id": self.dispute_id,
            "opened_at": format_event_time(self.opened_at),
            "deadline": format_event_time(self.deadline),
        }

    @classmethod
    def from_dict(cls, data: object) -> VerificationFailed:
        mapping = _decoded(
            data,
            frozenset(
                {
                    "predicate",
                    "reason",
                    "evidence_refs",
                    "metadata",
                    "duration_ms",
                    "dispute_id",
                    "opened_at",
                    "deadline",
                }
            ),
            "$payload.VerificationFailed",
        )
        return cls(
            predicate=PolicyRef.from_dict(mapping["predicate"]),
            reason=_as_str(mapping["reason"], "reason", max_len=2000),
            evidence_refs=_as_refs(mapping["evidence_refs"], "evidence_refs"),
            metadata=_as_mapping(mapping["metadata"], "metadata"),
            duration_ms=_as_int(mapping["duration_ms"], "duration_ms"),
            dispute_id=_as_str(mapping["dispute_id"], "dispute_id", max_len=128),
            opened_at=_as_timestamp(mapping["opened_at"], "opened_at"),
            deadline=_as_timestamp(mapping["deadline"], "deadline"),
        )


# --- E07 DisputeOpened ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class DisputeOpened(PayloadBase):
    """The buyer formally contests the delivery inside the dispute window."""

    EVENT_TYPE: ClassVar[str] = "DisputeOpened"

    dispute_id: str
    opened_by: Actor
    reason_code: str
    claim: str
    evidence_refs: tuple[str, ...]
    opened_at: datetime
    deadline: datetime

    def __post_init__(self) -> None:
        _as_str(self.dispute_id, "dispute_id", max_len=128)
        if not isinstance(self.opened_by, Actor):
            raise TypeError("DisputeOpened.opened_by must be Actor")
        if self.opened_by.role is not Role.BUYER:
            raise ValueError("only the buyer can open a dispute")
        _as_str(self.reason_code, "reason_code", max_len=64)
        _as_str(self.claim, "claim", max_len=4000)
        _as_refs(self.evidence_refs, "evidence_refs")
        opened = _as_aware(self.opened_at, "opened_at")
        deadline = _as_aware(self.deadline, "deadline")
        if deadline <= opened:
            raise ValueError("dispute deadline must be after opened_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "dispute_id": self.dispute_id,
            "opened_by": self.opened_by.to_dict(),
            "reason_code": self.reason_code,
            "claim": self.claim,
            "evidence_refs": list(self.evidence_refs),
            "opened_at": format_event_time(self.opened_at),
            "deadline": format_event_time(self.deadline),
        }

    @classmethod
    def from_dict(cls, data: object) -> DisputeOpened:
        mapping = _decoded(
            data,
            frozenset(
                {
                    "dispute_id",
                    "opened_by",
                    "reason_code",
                    "claim",
                    "evidence_refs",
                    "opened_at",
                    "deadline",
                }
            ),
            "$payload.DisputeOpened",
        )
        return cls(
            dispute_id=_as_str(mapping["dispute_id"], "dispute_id", max_len=128),
            opened_by=Actor.from_dict(mapping["opened_by"]),
            reason_code=_as_str(mapping["reason_code"], "reason_code", max_len=64),
            claim=_as_str(mapping["claim"], "claim", max_len=4000),
            evidence_refs=_as_refs(mapping["evidence_refs"], "evidence_refs"),
            opened_at=_as_timestamp(mapping["opened_at"], "opened_at"),
            deadline=_as_timestamp(mapping["deadline"], "deadline"),
        )


# --- E08 EvidenceAttached -------------------------------------------------


@dataclass(frozen=True, slots=True)
class EvidenceAttached(PayloadBase):
    """A fact event: evidence joined the trade. It never changes the status."""

    EVENT_TYPE: ClassVar[str] = "EvidenceAttached"

    evidence_id: str
    sha256: str
    kind: str
    uri: str
    size_bytes: int
    submitted_by: Actor
    attached_at: datetime
    description: str = ""
    media_type: str | None = None

    def __post_init__(self) -> None:
        _as_str(self.evidence_id, "evidence_id", max_len=128)
        _as_sha256(self.sha256, "sha256")
        _as_str(self.kind, "kind", max_len=64)
        _as_str(self.uri, "uri", max_len=2048)
        if self.media_type is not None:
            _as_str(self.media_type, "media_type", max_len=128, allow_empty=True)
        _as_int(self.size_bytes, "size_bytes")
        if not isinstance(self.submitted_by, Actor):
            raise TypeError("EvidenceAttached.submitted_by must be Actor")
        _as_aware(self.attached_at, "attached_at")
        _as_str(self.description, "description", max_len=2000, allow_empty=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "sha256": self.sha256,
            "kind": self.kind,
            "uri": self.uri,
            "media_type": self.media_type,
            "size_bytes": self.size_bytes,
            "submitted_by": self.submitted_by.to_dict(),
            "description": self.description,
            "attached_at": format_event_time(self.attached_at),
        }

    @classmethod
    def from_dict(cls, data: object) -> EvidenceAttached:
        mapping = _decoded(
            data,
            frozenset(
                {
                    "evidence_id",
                    "sha256",
                    "kind",
                    "uri",
                    "media_type",
                    "size_bytes",
                    "submitted_by",
                    "description",
                    "attached_at",
                }
            ),
            "$payload.EvidenceAttached",
        )
        return cls(
            evidence_id=_as_str(mapping["evidence_id"], "evidence_id", max_len=128),
            sha256=_as_sha256(mapping["sha256"], "sha256"),
            kind=_as_str(mapping["kind"], "kind", max_len=64),
            uri=_as_str(mapping["uri"], "uri", max_len=2048),
            media_type=_as_opt_str(mapping["media_type"], "media_type", max_len=128),
            size_bytes=_as_int(mapping["size_bytes"], "size_bytes"),
            submitted_by=Actor.from_dict(mapping["submitted_by"]),
            description=_as_str(
                mapping["description"], "description", max_len=2000, allow_empty=True
            ),
            attached_at=_as_timestamp(mapping["attached_at"], "attached_at"),
        )


# --- E09 SettlementReleased -----------------------------------------------


@dataclass(frozen=True, slots=True)
class SettlementReleased(PayloadBase):
    """The escrow paid the seller in full (after verification, or on timeout)."""

    EVENT_TYPE: ClassVar[str] = "SettlementReleased"

    released: Amount
    ledger_ref: str
    trigger: str
    settled_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.released, Amount):
            raise TypeError("SettlementReleased.released must be Amount")
        _as_str(self.ledger_ref, "ledger_ref", max_len=128)
        _as_role_str(self.trigger, "trigger", SETTLE_TRIGGERS)
        _as_aware(self.settled_at, "settled_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "released": self.released.to_dict(),
            "ledger_ref": self.ledger_ref,
            "trigger": self.trigger,
            "settled_at": format_event_time(self.settled_at),
        }

    @classmethod
    def from_dict(cls, data: object) -> SettlementReleased:
        mapping = _decoded(
            data,
            frozenset({"released", "ledger_ref", "trigger", "settled_at"}),
            "$payload.SettlementReleased",
        )
        return cls(
            released=Amount.from_dict(mapping["released"]),
            ledger_ref=_as_str(mapping["ledger_ref"], "ledger_ref", max_len=128),
            trigger=_as_role_str(mapping["trigger"], "trigger", SETTLE_TRIGGERS),
            settled_at=_as_timestamp(mapping["settled_at"], "settled_at"),
        )


# --- E10 ArbitrationDecided ----------------------------------------------


@dataclass(frozen=True, slots=True)
class ArbitrationDecided(PayloadBase):
    """The arbiter's call: release, refund, or split ``seller_bps`` to the seller.

    The two amounts are recorded explicitly (not recomputed at replay time), so
    the decision can be audited even if the split rule ever changes; replay
    still re-checks that they add up to the escrowed amount.
    """

    EVENT_TYPE: ClassVar[str] = "ArbitrationDecided"

    action: ArbitrationAction
    reason: str
    decided_by: str
    released: Amount
    refunded: Amount
    ledger_refs: tuple[str, ...]
    trigger: str
    decided_at: datetime
    evidence_refs: tuple[str, ...] = ()
    seller_bps: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.action, ArbitrationAction):
            raise TypeError("ArbitrationDecided.action must be ArbitrationAction")
        _as_str(self.reason, "reason", max_len=4000)
        _as_str(self.decided_by, "decided_by", max_len=128)
        if not isinstance(self.released, Amount) or not isinstance(self.refunded, Amount):
            raise TypeError("ArbitrationDecided amounts must be Amount")
        if self.released.currency != self.refunded.currency:
            raise ValueError("released and refunded must share one currency")
        _as_refs(self.ledger_refs, "ledger_refs")
        _as_role_str(self.trigger, "trigger", ARBITRATION_TRIGGERS)
        _as_aware(self.decided_at, "decided_at")
        _as_refs(self.evidence_refs, "evidence_refs")

        if self.action is ArbitrationAction.SPLIT:
            if self.seller_bps is None:
                raise ValueError("split decisions must carry seller_bps")
            _as_int(self.seller_bps, "seller_bps", maximum=MAX_SELLER_BPS)
            if self.released.minor + self.refunded.minor == 0:
                raise ValueError("split decisions must distribute a positive amount")
        else:
            if self.seller_bps is not None:
                raise ValueError("seller_bps is only meaningful for split decisions")
            if self.action is ArbitrationAction.RELEASE and self.refunded.minor != 0:
                raise ValueError("release decisions must not refund")
            if self.action is ArbitrationAction.REFUND and self.released.minor != 0:
                raise ValueError("refund decisions must not release")

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action.value,
            "reason": self.reason,
            "decided_by": self.decided_by,
            "released": self.released.to_dict(),
            "refunded": self.refunded.to_dict(),
            "ledger_refs": list(self.ledger_refs),
            "trigger": self.trigger,
            "evidence_refs": list(self.evidence_refs),
            "seller_bps": self.seller_bps,
            "decided_at": format_event_time(self.decided_at),
        }

    @classmethod
    def from_dict(cls, data: object) -> ArbitrationDecided:
        mapping = _decoded(
            data,
            frozenset(
                {
                    "action",
                    "reason",
                    "decided_by",
                    "released",
                    "refunded",
                    "ledger_refs",
                    "trigger",
                    "evidence_refs",
                    "seller_bps",
                    "decided_at",
                }
            ),
            "$payload.ArbitrationDecided",
        )
        bps = mapping["seller_bps"]
        return cls(
            action=ArbitrationAction(mapping["action"]),
            reason=_as_str(mapping["reason"], "reason", max_len=4000),
            decided_by=_as_str(mapping["decided_by"], "decided_by", max_len=128),
            released=Amount.from_dict(mapping["released"]),
            refunded=Amount.from_dict(mapping["refunded"]),
            ledger_refs=_as_refs(mapping["ledger_refs"], "ledger_refs"),
            trigger=_as_role_str(mapping["trigger"], "trigger", ARBITRATION_TRIGGERS),
            evidence_refs=_as_refs(mapping["evidence_refs"], "evidence_refs"),
            seller_bps=None if bps is None else _as_int(bps, "seller_bps", maximum=MAX_SELLER_BPS),
            decided_at=_as_timestamp(mapping["decided_at"], "decided_at"),
        )


@dataclass(frozen=True, slots=True)
class SecurityViolation(PayloadBase):
    """A fact event: a delivery was refused for suspected prompt injection."""

    EVENT_TYPE: ClassVar[str] = "SecurityViolation"

    delivery_id: str
    rule: str
    excerpt: str
    submitted_by: Actor
    detected_at: datetime

    def __post_init__(self) -> None:
        _as_str(self.delivery_id, "delivery_id", max_len=128)
        _as_str(self.rule, "rule", max_len=64)
        _as_str(self.excerpt, "excerpt", max_len=280, allow_empty=True)
        if not isinstance(self.submitted_by, Actor):
            raise TypeError("SecurityViolation.submitted_by must be Actor")
        _as_aware(self.detected_at, "detected_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "delivery_id": self.delivery_id,
            "rule": self.rule,
            "excerpt": self.excerpt,
            "submitted_by": self.submitted_by.to_dict(),
            "detected_at": format_event_time(self.detected_at),
        }

    @classmethod
    def from_dict(cls, data: object) -> SecurityViolation:
        mapping = _decoded(
            data,
            frozenset({"delivery_id", "rule", "excerpt", "submitted_by", "detected_at"}),
            "$payload.SecurityViolation",
        )
        return cls(
            delivery_id=_as_str(mapping["delivery_id"], "delivery_id", max_len=128),
            rule=_as_str(mapping["rule"], "rule", max_len=64),
            excerpt=_as_str(mapping["excerpt"], "excerpt", max_len=280, allow_empty=True),
            submitted_by=Actor.from_dict(mapping["submitted_by"]),
            detected_at=_as_timestamp(mapping["detected_at"], "detected_at"),
        )

@dataclass(frozen=True, slots=True)
class CommandCompensated(PayloadBase):
    """A fact event: a losing command was superseded and is now compensated.

    Emitted by the CRDT merge when two replicas race on the same logical step.
    The losing command is never silently dropped: this event records its
    command id, the winning command id, and why it lost, so the ledger keeps a
    complete audit trail of every command that was ever issued.
    """

    EVENT_TYPE: ClassVar[str] = "CommandCompensated"

    compensated_command_id: str
    compensated_event_id: str
    winning_command_id: str
    reason: str
    compensated_at: datetime

    def __post_init__(self) -> None:
        _as_str(self.compensated_command_id, "compensated_command_id", max_len=128)
        _as_str(self.compensated_event_id, "compensated_event_id", max_len=128)
        _as_str(self.winning_command_id, "winning_command_id", max_len=128)
        _as_str(self.reason, "reason", max_len=280, allow_empty=True)
        _as_aware(self.compensated_at, "compensated_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "compensated_command_id": self.compensated_command_id,
            "compensated_event_id": self.compensated_event_id,
            "winning_command_id": self.winning_command_id,
            "reason": self.reason,
            "compensated_at": format_event_time(self.compensated_at),
        }

    @classmethod
    def from_dict(cls, data: object) -> CommandCompensated:
        mapping = _decoded(
            data,
            frozenset(
                {
                    "compensated_command_id",
                    "compensated_event_id",
                    "winning_command_id",
                    "reason",
                    "compensated_at",
                }
            ),
            "$payload.CommandCompensated",
        )
        return cls(
            compensated_command_id=_as_str(
                mapping["compensated_command_id"], "compensated_command_id", max_len=128
            ),
            compensated_event_id=_as_str(
                mapping["compensated_event_id"], "compensated_event_id", max_len=128
            ),
            winning_command_id=_as_str(
                mapping["winning_command_id"], "winning_command_id", max_len=128
            ),
            reason=_as_str(mapping["reason"], "reason", max_len=280, allow_empty=True),
            compensated_at=_as_timestamp(mapping["compensated_at"], "compensated_at"),
        )
