"""Event envelopes: the draft a command produces, and the stored event.

Layout of the hash chain (DESIGN.md §6.1):

    hash = sha256("agent-deal/event/v1" ‖ prev_hash ‖ canonical_json(envelope))

The envelope that gets hashed contains every field **except** ``hash`` and
``global_seq``: the hash must be reproducible before the store assigns a global
sequence number.

``hash`` is a derived field.  It is recomputed in ``__post_init__`` and on
``from_dict``, so a caller cannot pin a wrong digest; ``global_seq`` is excluded
from the hash so that P2 can assign it at insert time without invalidating the
chain.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from agent_deal.canonical import canonical_json, from_canonical_json, strict_mapping
from agent_deal.errors import SchemaVersionError
from agent_deal.events.catalog import decode_payload, payload_class
from agent_deal.events.payloads import PayloadBase
from agent_deal.hashing import GENESIS_PREV_HASH, event_hash, is_hex_digest
from agent_deal.models.actors import Actor
from agent_deal.models.state import format_event_time, parse_event_time

__all__ = ["SCHEMA_VERSION", "EventDraft", "TradeEvent"]

SCHEMA_VERSION = 1

_ENVELOPE_FIELDS = frozenset(
    {
        "event_id",
        "trade_id",
        "seq",
        "event_type",
        "actor",
        "payload",
        "created_at",
        "command_id",
        "prev_hash",
        "hash",
        "schema_version",
        "global_seq",
    }
)


def _require_id(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be str, got {type(value).__name__}")
    if not value.strip():
        raise ValueError(f"{field_name} must not be empty")
    if len(value) > 128:
        raise ValueError(f"{field_name} must be at most 128 characters")
    return value


def _require_aware(value: object, field_name: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{field_name} must be datetime, got {type(value).__name__}")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return value.astimezone(UTC)


def _validate(
    *,
    event_id: str,
    trade_id: str,
    seq: int,
    event_type: str,
    actor: Actor,
    payload: PayloadBase,
    created_at: datetime,
    command_id: str,
    prev_hash: str,
    schema_version: int,
) -> None:
    _require_id(event_id, "event_id")
    _require_id(trade_id, "trade_id")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
        raise ValueError("seq must be a positive int")
    if not isinstance(actor, Actor):
        raise TypeError(f"actor must be Actor, got {type(actor).__name__}")
    if not isinstance(payload, PayloadBase):
        raise TypeError(f"payload must be a payload object, got {type(payload).__name__}")
    expected_class = payload_class(event_type)
    if type(payload) is not expected_class:
        raise ValueError(
            f"event_type {event_type!r} does not match payload class {type(payload).__name__}"
        )
    _require_aware(created_at, "created_at")
    _require_id(command_id, "command_id")
    if not is_hex_digest(prev_hash):
        raise ValueError("prev_hash must be a 64-character lowercase hex digest")
    if schema_version != SCHEMA_VERSION:
        raise SchemaVersionError(SCHEMA_VERSION, schema_version)


@dataclass(frozen=True, slots=True)
class EventDraft:
    """A validated event that has not been stored yet (no hash, no global_seq)."""

    event_id: str
    trade_id: str
    seq: int
    event_type: str
    actor: Actor
    payload: PayloadBase
    created_at: datetime
    command_id: str
    prev_hash: str = GENESIS_PREV_HASH
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _validate(
            event_id=self.event_id,
            trade_id=self.trade_id,
            seq=self.seq,
            event_type=self.event_type,
            actor=self.actor,
            payload=self.payload,
            created_at=self.created_at,
            command_id=self.command_id,
            prev_hash=self.prev_hash,
            schema_version=self.schema_version,
        )

    def to_event(self) -> TradeEvent:
        """Materialize the stored form, computing its hash."""
        return TradeEvent(
            event_id=self.event_id,
            trade_id=self.trade_id,
            seq=self.seq,
            event_type=self.event_type,
            actor=self.actor,
            payload=self.payload,
            created_at=self.created_at,
            command_id=self.command_id,
            prev_hash=self.prev_hash,
            schema_version=self.schema_version,
        )


@dataclass(frozen=True, slots=True)
class TradeEvent:
    """A stored event: the draft plus its derived hash and global position."""

    event_id: str
    trade_id: str
    seq: int
    event_type: str
    actor: Actor
    payload: PayloadBase
    created_at: datetime
    command_id: str
    prev_hash: str
    hash: str = ""
    schema_version: int = SCHEMA_VERSION
    global_seq: int | None = None

    def __post_init__(self) -> None:
        _validate(
            event_id=self.event_id,
            trade_id=self.trade_id,
            seq=self.seq,
            event_type=self.event_type,
            actor=self.actor,
            payload=self.payload,
            created_at=self.created_at,
            command_id=self.command_id,
            prev_hash=self.prev_hash,
            schema_version=self.schema_version,
        )
        if self.global_seq is not None and (
            isinstance(self.global_seq, bool)
            or not isinstance(self.global_seq, int)
            or self.global_seq < 1
        ):
            raise ValueError("global_seq must be a positive int or None")
        # Derived, never trusted: recompute even if a value was passed in.
        object.__setattr__(self, "hash", event_hash(self.hashable_envelope()))

    def hashable_envelope(self) -> dict[str, Any]:
        """Envelope as it enters the hash: everything but ``hash``/``global_seq``."""
        return {
            "event_id": self.event_id,
            "trade_id": self.trade_id,
            "seq": self.seq,
            "event_type": self.event_type,
            "actor": self.actor.to_dict(),
            "payload": self.payload.to_dict(),
            "created_at": format_event_time(self.created_at),
            "command_id": self.command_id,
            "prev_hash": self.prev_hash,
            "schema_version": self.schema_version,
        }

    def to_dict(self) -> dict[str, Any]:
        data = self.hashable_envelope()
        data["hash"] = self.hash
        data["global_seq"] = self.global_seq
        return data

    def to_canonical_json(self) -> bytes:
        return canonical_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: object) -> TradeEvent:
        """Decode an event, enforcing the schema version and exact field set."""
        mapping = strict_mapping(data, _ENVELOPE_FIELDS, "$event")
        version = mapping["schema_version"]
        if version != SCHEMA_VERSION:
            raise SchemaVersionError(SCHEMA_VERSION, version)
        event_type = mapping["event_type"]
        payload = decode_payload(event_type, mapping["payload"])
        return cls(
            event_id=mapping["event_id"],
            trade_id=mapping["trade_id"],
            seq=mapping["seq"],
            event_type=event_type,
            actor=Actor.from_dict(mapping["actor"]),
            payload=payload,
            created_at=parse_event_time(mapping["created_at"]),
            command_id=mapping["command_id"],
            prev_hash=mapping["prev_hash"],
            hash="",  # derived; the constructor recomputes it
            schema_version=version,
            global_seq=mapping["global_seq"],
        )

    @classmethod
    def from_canonical_json(cls, data: bytes | str) -> TradeEvent:
        return cls.from_dict(from_canonical_json(data))
