"""Event envelopes: the draft a command produces, and the stored event.

Layout of the hash chain (DESIGN.md §6.1):

    hash = sha256("agent-deal/event/v1" ‖ prev_hash ‖ canonical_json(envelope))

The hashed envelope contains the **business facts only**: who, what, when and
why.  ``trace_id`` / ``span_id`` (W3C Trace Context telemetry) and the wire
``schema_version`` are *not* hashed, which is what makes a v1 ledger verifiable
under v2 without rewriting it: a v1 event has no trace fields, and its original
hash was computed over the same business subset.

``trace_id`` / ``span_id`` are still persisted with the event (see the store),
they just do not change the chain's meaning.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from agent_deal.canonical import canonical_json, from_canonical_json, strict_mapping
from agent_deal.errors import SchemaVersionError
from agent_deal.events.catalog import decode_payload, payload_class
from agent_deal.events.payloads import PayloadBase
from agent_deal.hashing import GENESIS_PREV_HASH, event_hash, is_hex_digest
from agent_deal.models.actors import Actor
from agent_deal.models.did import DID, DIDError
from agent_deal.models.state import format_event_time, parse_event_time

__all__ = [
    "SCHEMA_VERSION",
    "SUPPORTED_SCHEMA_VERSIONS",
    "EventDraft",
    "TradeEvent",
    "sign_event",
    "signing_payload",
    "verify_event_signature",
]

SCHEMA_VERSION = 2
SUPPORTED_SCHEMA_VERSIONS = (1, 2)

TRACE_ID_HEX_LEN = 32
SPAN_ID_HEX_LEN = 16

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
        "trace_id",
        "span_id",
        "signer_did",
        "actor_signature",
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


def _opt_hex(value: object, size: int, field_name: str) -> str:
    """Empty string, or exactly ``size`` lowercase hex characters."""
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be str, got {type(value).__name__}")
    if value == "":
        return value
    if len(value) != size:
        raise ValueError(f"{field_name} must be {size} hex characters or empty")
    if any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{field_name} must be lowercase hex")
    return value


_SIGNATURE_HEX_LEN = 128


def _opt_did(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be str, got {type(value).__name__}")
    if value == "":
        return value
    try:
        DID.parse(value)
    except DIDError as exc:
        raise ValueError(f"{field_name} must be a valid DID or empty") from exc
    return value


def _opt_signature(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be str, got {type(value).__name__}")
    if value == "":
        return value
    if len(value) != _SIGNATURE_HEX_LEN or any(c not in "0123456789abcdef" for c in value):
        raise ValueError(
            f"{field_name} must be {_SIGNATURE_HEX_LEN} lowercase hex characters or empty"
        )
    return value


#: The fields a signature covers: the command's business identity.
#: ``event_id`` / ``seq`` / ``created_at`` / ``prev_hash`` are assigned by the
#: store at append time, so the actor signs what the actor controls.
_SIGNATURE_FIELDS = (
    "trade_id",
    "event_type",
    "actor",
    "payload",
    "command_id",
    "schema_version",
)


def signing_payload(envelope: dict[str, Any]) -> bytes:
    """The bytes an actor signs: trade + action + payload + command id."""
    return canonical_json({key: envelope[key] for key in _SIGNATURE_FIELDS})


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
    trace_id: str,
    span_id: str,
    signer_did: str,
    actor_signature: str,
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
    _opt_hex(trace_id, TRACE_ID_HEX_LEN, "trace_id")
    _opt_hex(span_id, SPAN_ID_HEX_LEN, "span_id")
    _opt_did(signer_did, "signer_did")
    _opt_signature(actor_signature, "actor_signature")
    if not is_hex_digest(prev_hash):
        raise ValueError("prev_hash must be a 64-character lowercase hex digest")
    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        raise SchemaVersionError(SCHEMA_VERSION, schema_version)


def _hashable(event: Any) -> dict[str, Any]:
    """The hashed subset: business facts, plus the signature when present.

    Legacy (unsigned) events keep the pre-signature hash domain, so an old chain
    keeps verifying; a signed event hashes its ``signer_did``/``actor_signature``
    too, making the signature tamper-evident.
    """
    envelope: dict[str, Any] = {
        "event_id": event.event_id,
        "trade_id": event.trade_id,
        "seq": event.seq,
        "event_type": event.event_type,
        "actor": event.actor.to_dict(),
        "payload": event.payload.to_dict(),
        "created_at": format_event_time(event.created_at),
        "command_id": event.command_id,
        "prev_hash": event.prev_hash,
        "schema_version": event.schema_version,
    }
    if event.signer_did or event.actor_signature:
        envelope["signer_did"] = event.signer_did
        envelope["actor_signature"] = event.actor_signature
    return envelope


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
    trace_id: str = ""
    span_id: str = ""
    signer_did: str = ""
    actor_signature: str = ""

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
            trace_id=self.trace_id,
            span_id=self.span_id,
            signer_did=self.signer_did,
            actor_signature=self.actor_signature,
            prev_hash=self.prev_hash,
            schema_version=self.schema_version,
        )

    def hashable_envelope(self) -> dict[str, Any]:
        return _hashable(self)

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
            trace_id=self.trace_id,
            span_id=self.span_id,
            signer_did=self.signer_did,
            actor_signature=self.actor_signature,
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
    trace_id: str = ""
    span_id: str = ""
    signer_did: str = ""
    actor_signature: str = ""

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
            trace_id=self.trace_id,
            span_id=self.span_id,
            signer_did=self.signer_did,
            actor_signature=self.actor_signature,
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
        return _hashable(self)

    def persisted_envelope(self) -> dict[str, Any]:
        """What a store writes: the hashed subset plus telemetry."""
        return {
            **self.hashable_envelope(),
            "trace_id": self.trace_id,
            "span_id": self.span_id,
        }

    def to_dict(self) -> dict[str, Any]:
        data = self.persisted_envelope()
        data["hash"] = self.hash
        data["global_seq"] = self.global_seq
        return data

    def to_canonical_json(self) -> bytes:
        return canonical_json(self.to_dict())

    @classmethod
    def from_dict(cls, data: object) -> TradeEvent:
        """Decode an event, upcasting a v1 envelope to the current shape."""
        if not isinstance(data, dict):
            raise TypeError(f"event must be a mapping, got {type(data).__name__}")
        version = data.get("schema_version")
        if version == 1:
            # v1 predates trace context: inject the empty telemetry, keep the version
            # so the recomputed hash still matches the original chain link.
            data = {
                **data,
                "trace_id": data.get("trace_id", ""),
                "span_id": data.get("span_id", ""),
            }
        elif version != SCHEMA_VERSION:
            actual = version if isinstance(version, int) else -1
            raise SchemaVersionError(SCHEMA_VERSION, actual)
        # A pre-signature event has no signature fields; default them to empty
        # so the old envelope still decodes (the hash stays the old domain).
        data = {
            **data,
            "signer_did": data.get("signer_did", ""),
            "actor_signature": data.get("actor_signature", ""),
        }
        mapping = strict_mapping(data, _ENVELOPE_FIELDS, "$event")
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
            trace_id=mapping["trace_id"],
            span_id=mapping["span_id"],
            signer_did=mapping["signer_did"],
            actor_signature=mapping["actor_signature"],
            prev_hash=mapping["prev_hash"],
            hash="",  # derived; the constructor recomputes it
            schema_version=version,
            global_seq=mapping["global_seq"],
        )

    @classmethod
    def from_canonical_json(cls, data: bytes | str) -> TradeEvent:
        return cls.from_dict(from_canonical_json(data))


def sign_event(draft: EventDraft, identity: Any) -> EventDraft:
    """Return a copy of ``draft`` signed by ``identity`` (a did:key holder)."""
    signature = identity.sign(signing_payload(draft.hashable_envelope()))
    return dataclasses.replace(
        draft, signer_did=str(identity.did), actor_signature=signature.hex()
    )


def verify_event_signature(event: TradeEvent) -> bool:
    """True iff the event carries a valid signature from ``signer_did``."""
    if not event.signer_did or not event.actor_signature:
        return False
    try:
        did = DID.parse(event.signer_did)
        signature = bytes.fromhex(event.actor_signature)
    except (DIDError, ValueError):
        return False
    return did.verify(signing_payload(event.hashable_envelope()), signature)
