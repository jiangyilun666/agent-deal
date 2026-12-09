"""The domain model: terms, derived state, and the read-only view.

Two objects matter here:

* :class:`TradeState` -- the full derived state, built only by ``replay``.
* :class:`TradeView` -- the frozen projection that guards and (from P4) policies
  receive.  It carries ``state_hash``, the deterministic digest of its own
  projection, which is how replay equality is asserted.

Event timestamps have exactly one wire format, pinned by tests:

    YYYY-MM-DDTHH:MM:SS.ffffffZ      (UTC, microseconds, 'Z' suffix)

Model objects hold ``datetime``; payload mappings hold the string.  Conversion
happens in ``to_dict`` / ``from_dict`` via :func:`format_event_time` and
:func:`parse_event_time`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from typing import Any

from agent_deal.canonical import canonical_json, strict_mapping
from agent_deal.hashing import is_hex_digest, sha256_hex
from agent_deal.models.actors import Actor
from agent_deal.models.enums import TradeStatus
from agent_deal.models.money import Amount

__all__ = [
    "EVENT_TIME_FORMAT",
    "ArtifactRef",
    "Delivery",
    "Dispute",
    "EvidenceRef",
    "PolicyRef",
    "TradeState",
    "TradeTerms",
    "TradeView",
    "format_event_time",
    "parse_event_time",
]

EVENT_TIME_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
_EVENT_TIME_PATTERN = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z\Z")

_TERMS_FIELDS = frozenset(
    {
        "title",
        "description",
        "amount",
        "delivery_deadline",
        "dispute_window_s",
        "verification_timeout_s",
        "settlement_timeout_s",
        "arbitration_timeout_s",
        "verification_policy",
        "arbitration_policy",
        "required_evidence_kinds",
        "artifact_hash",
        "metadata",
        "stake_bps",
    }
)
_POLICY_FIELDS = frozenset({"name", "version", "config"})
_ARTIFACT_FIELDS = frozenset({"path", "sha256", "size_bytes", "media_type"})

_MAX_TITLE = 200
_MAX_DESCRIPTION = 4000
_MAX_PATH = 512


def format_event_time(value: datetime) -> str:
    """Render an aware datetime as ``YYYY-MM-DDTHH:MM:SS.ffffffZ`` (UTC)."""
    if not isinstance(value, datetime):
        raise TypeError(f"expected datetime, got {type(value).__name__}")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("event timestamps must be timezone-aware; naive datetimes are rejected")
    return value.astimezone(UTC).strftime(EVENT_TIME_FORMAT)


def _opt_event_time(value: datetime | None) -> str | None:
    return None if value is None else format_event_time(value)


def parse_event_time(text: str) -> datetime:
    """Parse the single accepted timestamp format, strictly.

    Anything else -- offsets, missing microseconds, lowercase ``z``, trailing
    whitespace -- is rejected rather than guessed at.
    """
    if not isinstance(text, str):
        raise TypeError(f"expected str timestamp, got {type(text).__name__}")
    if not _EVENT_TIME_PATTERN.match(text):
        raise ValueError(
            f"timestamp must match YYYY-MM-DDTHH:MM:SS.ffffffZ, got {text!r}"
        )
    return datetime.strptime(text, EVENT_TIME_FORMAT).replace(tzinfo=UTC)


def _require_aware(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{field_name} must be datetime, got {type(value).__name__}")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return value.astimezone(UTC)


def _require_whole_seconds(value: timedelta, field_name: str) -> int:
    if not isinstance(value, timedelta):
        raise TypeError(f"{field_name} must be timedelta, got {type(value).__name__}")
    if value != timedelta(seconds=int(value.total_seconds())):
        raise ValueError(f"{field_name} must be a whole number of seconds")
    seconds = int(value.total_seconds())
    if seconds <= 0:
        raise ValueError(f"{field_name} must be positive")
    return seconds


def _freeze_mapping(value: Mapping[str, Any], field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field_name} must be a mapping, got {type(value).__name__}")
    for key in value:
        if not isinstance(key, str):
            raise TypeError(f"{field_name} keys must be strings")
    return MappingProxyType(dict(value))


def _text(value: object, field_name: str, *, max_len: int, allow_empty: bool = True) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be str, got {type(value).__name__}")
    if not allow_empty and not value.strip():
        raise ValueError(f"{field_name} must not be empty")
    if len(value) > max_len:
        raise ValueError(f"{field_name} must be at most {max_len} characters")
    return value


@dataclass(frozen=True, slots=True)
class PolicyRef:
    """A versioned reference to a pluggable rule.

    Stored in the terms *and* in the verification event, so that a replay can
    explain which rule was applied even after the code changed.
    """

    name: str
    version: str
    config: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _text(self.name, "policy name", max_len=64, allow_empty=False)
        _text(self.version, "policy version", max_len=32, allow_empty=False)
        object.__setattr__(self, "config", _freeze_mapping(self.config, "policy config"))

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "version": self.version, "config": dict(self.config)}

    @classmethod
    def from_dict(cls, data: object) -> PolicyRef:
        mapping = strict_mapping(data, _POLICY_FIELDS, "$policy")
        return cls(
            name=mapping["name"],
            version=mapping["version"],
            config=mapping["config"],
        )


def _check_relative_path(path: str) -> None:
    if not path:
        raise ValueError("artifact path must not be empty")
    if len(path) > _MAX_PATH:
        raise ValueError(f"artifact path must be at most {_MAX_PATH} characters")
    if path.startswith(("/", "\\")):
        raise ValueError(f"artifact path must be relative, got {path!r}")
    if re.match(r"\A[A-Za-z]:", path):
        raise ValueError(f"artifact path must not carry a drive letter, got {path!r}")
    if ".." in path.split("/"):
        raise ValueError(f"artifact path must not traverse upwards, got {path!r}")


@dataclass(frozen=True, slots=True)
class ArtifactRef:
    """One file of a delivery, identified by content hash."""

    path: str
    sha256: str
    size_bytes: int = 0
    media_type: str | None = None

    def __post_init__(self) -> None:
        _check_relative_path(self.path)
        if not is_hex_digest(self.sha256):
            raise ValueError("artifact sha256 must be a 64-character lowercase hex digest")
        if isinstance(self.size_bytes, bool) or not isinstance(self.size_bytes, int):
            raise TypeError("artifact size_bytes must be int")
        if self.size_bytes < 0:
            raise ValueError("artifact size_bytes must be non-negative")
        if self.media_type is not None:
            _text(self.media_type, "artifact media_type", max_len=128, allow_empty=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "media_type": self.media_type,
        }

    @classmethod
    def from_dict(cls, data: object) -> ArtifactRef:
        mapping = strict_mapping(data, _ARTIFACT_FIELDS, "$artifact")
        return cls(
            path=mapping["path"],
            sha256=mapping["sha256"],
            size_bytes=mapping["size_bytes"],
            media_type=mapping["media_type"],
        )


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    """A pointer to immutable evidence: id plus kind, no body."""

    evidence_id: str
    kind: str

    def __post_init__(self) -> None:
        _text(self.evidence_id, "evidence_id", max_len=128, allow_empty=False)
        _text(self.kind, "evidence kind", max_len=64, allow_empty=False)

    def to_dict(self) -> dict[str, Any]:
        return {"evidence_id": self.evidence_id, "kind": self.kind}

    @classmethod
    def from_dict(cls, data: object) -> EvidenceRef:
        mapping = strict_mapping(data, frozenset({"evidence_id", "kind"}), "$evidence_ref")
        return cls(evidence_id=mapping["evidence_id"], kind=mapping["kind"])


@dataclass(frozen=True, slots=True)
class TradeTerms:
    """Everything the two parties agreed on before money moved.

    Window lengths are stored as whole seconds on the wire (``*_s``), not as
    ISO-8601 durations: integers round-trip exactly and need no parser.
    """

    title: str
    amount: Amount
    dispute_window: timedelta
    verification_timeout: timedelta
    settlement_timeout: timedelta
    arbitration_timeout: timedelta
    verification_policy: PolicyRef
    arbitration_policy: PolicyRef
    description: str = ""
    delivery_deadline: datetime | None = None
    artifact_hash: str | None = None
    required_evidence_kinds: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    stake_bps: int = 0

    def __post_init__(self) -> None:
        _text(self.title, "title", max_len=_MAX_TITLE, allow_empty=False)
        if isinstance(self.stake_bps, bool) or not isinstance(self.stake_bps, int):
            raise TypeError(f"stake_bps must be int, got {type(self.stake_bps).__name__}")
        if not 0 <= self.stake_bps <= 10_000:
            raise ValueError("stake_bps must be in [0, 10000]")
        _text(self.description, "description", max_len=_MAX_DESCRIPTION)
        if not isinstance(self.amount, Amount):
            raise TypeError("terms.amount must be Amount")
        if self.delivery_deadline is not None:
            object.__setattr__(
                self,
                "delivery_deadline",
                _require_aware(self.delivery_deadline, "delivery_deadline"),
            )
        if self.artifact_hash is not None and not is_hex_digest(self.artifact_hash):
            raise ValueError("terms.artifact_hash must be a 64-hex digest or None")
        for name in (
            "dispute_window",
            "verification_timeout",
            "settlement_timeout",
            "arbitration_timeout",
        ):
            _require_whole_seconds(getattr(self, name), name)
        if not isinstance(self.verification_policy, PolicyRef):
            raise TypeError("terms.verification_policy must be PolicyRef")
        if not isinstance(self.arbitration_policy, PolicyRef):
            raise TypeError("terms.arbitration_policy must be PolicyRef")
        kinds = tuple(dict.fromkeys(self.required_evidence_kinds))
        for kind in kinds:
            _text(kind, "required evidence kind", max_len=64, allow_empty=False)
        object.__setattr__(self, "required_evidence_kinds", kinds)
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata, "terms.metadata"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "description": self.description,
            "amount": self.amount.to_dict(),
            "delivery_deadline": _opt_event_time(self.delivery_deadline),
            "dispute_window_s": int(self.dispute_window.total_seconds()),
            "verification_timeout_s": int(self.verification_timeout.total_seconds()),
            "settlement_timeout_s": int(self.settlement_timeout.total_seconds()),
            "arbitration_timeout_s": int(self.arbitration_timeout.total_seconds()),
            "verification_policy": self.verification_policy.to_dict(),
            "arbitration_policy": self.arbitration_policy.to_dict(),
            "required_evidence_kinds": list(self.required_evidence_kinds),
            "artifact_hash": self.artifact_hash,
            "metadata": dict(self.metadata),
            "stake_bps": self.stake_bps,
        }

    @classmethod
    def from_dict(cls, data: object) -> TradeTerms:
        if isinstance(data, dict):
            data = {**data, "stake_bps": data.get("stake_bps", 0)}
        mapping = strict_mapping(data, _TERMS_FIELDS, "$terms")
        deadline = mapping["delivery_deadline"]
        return cls(
            title=mapping["title"],
            description=mapping["description"],
            amount=Amount.from_dict(mapping["amount"]),
            delivery_deadline=None if deadline is None else parse_event_time(deadline),
            dispute_window=timedelta(seconds=mapping["dispute_window_s"]),
            verification_timeout=timedelta(seconds=mapping["verification_timeout_s"]),
            settlement_timeout=timedelta(seconds=mapping["settlement_timeout_s"]),
            arbitration_timeout=timedelta(seconds=mapping["arbitration_timeout_s"]),
            verification_policy=PolicyRef.from_dict(mapping["verification_policy"]),
            arbitration_policy=PolicyRef.from_dict(mapping["arbitration_policy"]),
            required_evidence_kinds=tuple(mapping["required_evidence_kinds"]),
            artifact_hash=mapping["artifact_hash"],
            metadata=mapping["metadata"],
            stake_bps=mapping["stake_bps"],
        )


@dataclass(frozen=True, slots=True)
class TradeState:
    """Full derived state, produced only by ``machine.replay``.

    Never written directly: P2 stores events only, and P6 exposes no setter.
    ``version`` equals the ``seq`` of the last applied event.
    """

    trade_id: str
    status: TradeStatus
    terms: TradeTerms
    buyer: Actor
    seller: Actor
    version: int
    created_at: datetime
    updated_at: datetime
    reserved_minor: int = 0
    released_minor: int = 0
    refunded_minor: int = 0
    delivered_at: datetime | None = None
    verified_at: datetime | None = None
    disputed_at: datetime | None = None
    delivery_id: str | None = None
    dispute_id: str | None = None
    evidence: tuple[EvidenceRef, ...] = ()
    outcome: str | None = None

    def to_view(self) -> TradeView:
        return TradeView(
            trade_id=self.trade_id,
            status=self.status,
            version=self.version,
            terms=self.terms,
            buyer=self.buyer,
            seller=self.seller,
            reserved_minor=self.reserved_minor,
            released_minor=self.released_minor,
            refunded_minor=self.refunded_minor,
            created_at=self.created_at,
            updated_at=self.updated_at,
            delivered_at=self.delivered_at,
            verified_at=self.verified_at,
            disputed_at=self.disputed_at,
            delivery_id=self.delivery_id,
            dispute_id=self.dispute_id,
            evidence=self.evidence,
            outcome=self.outcome,
        )


@dataclass(frozen=True, slots=True)
class TradeView:
    """The read-only projection guards and policies receive.

    ``state_hash`` is **derived**: it is recomputed in ``__post_init__`` over the
    deterministic projection (all fields except ``state_hash`` itself), so a
    caller cannot inject a wrong hash.  Two views with equal content always have
    equal hashes, and touching any field changes the hash.
    """

    trade_id: str
    status: TradeStatus
    version: int
    terms: TradeTerms
    buyer: Actor
    seller: Actor
    reserved_minor: int
    released_minor: int
    refunded_minor: int
    created_at: datetime
    updated_at: datetime
    delivered_at: datetime | None = None
    verified_at: datetime | None = None
    disputed_at: datetime | None = None
    delivery_id: str | None = None
    dispute_id: str | None = None
    evidence: tuple[EvidenceRef, ...] = ()
    outcome: str | None = None
    state_hash: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "state_hash", sha256_hex(canonical_json(self.projection())))

    def projection(self) -> dict[str, Any]:
        """The deterministic, JSON-safe projection that ``state_hash`` covers."""
        return {
            "trade_id": self.trade_id,
            "status": self.status.value,
            "version": self.version,
            "terms": self.terms.to_dict(),
            "buyer": self.buyer.to_dict(),
            "seller": self.seller.to_dict(),
            "reserved_minor": self.reserved_minor,
            "released_minor": self.released_minor,
            "refunded_minor": self.refunded_minor,
            "created_at": format_event_time(self.created_at),
            "updated_at": format_event_time(self.updated_at),
            "delivered_at": _opt_event_time(self.delivered_at),
            "verified_at": _opt_event_time(self.verified_at),
            "disputed_at": _opt_event_time(self.disputed_at),
            "delivery_id": self.delivery_id,
            "dispute_id": self.dispute_id,
            "evidence": [item.to_dict() for item in self.evidence],
            "outcome": self.outcome,
        }

    def to_state(self) -> TradeState:
        """Rebuild the mutable-while-replaying state from this view."""
        return TradeState(
            trade_id=self.trade_id,
            status=self.status,
            terms=self.terms,
            buyer=self.buyer,
            seller=self.seller,
            version=self.version,
            created_at=self.created_at,
            updated_at=self.updated_at,
            reserved_minor=self.reserved_minor,
            released_minor=self.released_minor,
            refunded_minor=self.refunded_minor,
            delivered_at=self.delivered_at,
            verified_at=self.verified_at,
            disputed_at=self.disputed_at,
            delivery_id=self.delivery_id,
            dispute_id=self.dispute_id,
            evidence=self.evidence,
            outcome=self.outcome,
        )

    @classmethod
    def from_projection(cls, data: Mapping[str, Any]) -> TradeView:
        """Rebuild a view from :meth:`projection` (snapshot restore)."""
        return cls(
            trade_id=data["trade_id"],
            status=TradeStatus(data["status"]),
            version=data["version"],
            terms=TradeTerms.from_dict(data["terms"]),
            buyer=Actor.from_dict(data["buyer"]),
            seller=Actor.from_dict(data["seller"]),
            reserved_minor=data["reserved_minor"],
            released_minor=data["released_minor"],
            refunded_minor=data["refunded_minor"],
            created_at=parse_event_time(data["created_at"]),
            updated_at=parse_event_time(data["updated_at"]),
            delivered_at=_parse_opt_time(data["delivered_at"]),
            verified_at=_parse_opt_time(data["verified_at"]),
            disputed_at=_parse_opt_time(data["disputed_at"]),
            delivery_id=data["delivery_id"],
            dispute_id=data["dispute_id"],
            evidence=tuple(EvidenceRef.from_dict(item) for item in data["evidence"]),
            outcome=data["outcome"],
        )


def _parse_opt_time(value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("timestamp must be a string or None")
    return parse_event_time(value)


@dataclass(frozen=True, slots=True)
class Delivery:
    """What the seller handed over -- the read model handed to policies.

    Built by P5 from a ``DeliverySubmitted`` event; not itself persisted.
    """

    delivery_id: str
    summary: str
    artifacts: tuple[ArtifactRef, ...]
    manifest_sha256: str
    evidence_refs: tuple[str, ...]
    submitted_at: datetime
    commit: str | None = None

    def __post_init__(self) -> None:
        _text(self.delivery_id, "delivery_id", max_len=128, allow_empty=False)
        _text(self.summary, "summary", max_len=2000, allow_empty=True)
        if not isinstance(self.artifacts, tuple) or not self.artifacts:
            raise ValueError("delivery must carry at least one artifact")
        for artifact in self.artifacts:
            if not isinstance(artifact, ArtifactRef):
                raise TypeError("delivery artifacts must be ArtifactRef")
        if not is_hex_digest(self.manifest_sha256):
            raise ValueError("manifest_sha256 must be a 64-hex digest")
        for ref in self.evidence_refs:
            _text(ref, "evidence ref", max_len=128, allow_empty=False)
        _require_aware(self.submitted_at, "submitted_at")
        if self.commit is not None:
            _text(self.commit, "commit", max_len=128, allow_empty=False)


@dataclass(frozen=True, slots=True)
class Dispute:
    """A buyer's formal contest -- the read model handed to arbiters.

    Built by P5 from a ``DisputeOpened`` / ``VerificationFailed`` event.
    """

    dispute_id: str
    opened_by: Actor
    reason_code: str
    claim: str
    evidence_refs: tuple[str, ...]
    opened_at: datetime
    deadline: datetime

    def __post_init__(self) -> None:
        _text(self.dispute_id, "dispute_id", max_len=128, allow_empty=False)
        if not isinstance(self.opened_by, Actor):
            raise TypeError("dispute.opened_by must be Actor")
        _text(self.reason_code, "reason_code", max_len=64, allow_empty=False)
        _text(self.claim, "claim", max_len=4000, allow_empty=False)
        for ref in self.evidence_refs:
            _text(ref, "evidence ref", max_len=128, allow_empty=False)
        opened = _require_aware(self.opened_at, "opened_at")
        deadline = _require_aware(self.deadline, "deadline")
        if deadline <= opened:
            raise ValueError("dispute deadline must be after opened_at")
