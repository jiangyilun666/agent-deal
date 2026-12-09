"""Signed gossip messages: authentication, tamper-evidence, anti-replay.

Every message on the wire is a :class:`SignedMessage`:

    signature = Ed25519(sender_key, canonical_json({"body", "sender", "seq"}))

The receiver verifies the signature against the ``did:key`` in ``sender`` and
then checks ``seq`` against the last seq it saw from that sender.  A replayed
or out-of-order message is refused, so an observer cannot record a ``fund`` and
re-inject it later.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass

from agent_deal.canonical import canonical_json
from agent_deal.models.did import DID, DIDError

__all__ = [
    "MessageError",
    "ReplayGuard",
    "SignedMessage",
    "sign_message",
    "verify_message",
]


class MessageError(Exception):
    """A gossip message is forged, replayed, or malformed."""


def _payload(sender: str, seq: int, body: dict) -> bytes:
    return canonical_json({"body": body, "sender": sender, "seq": seq})


@dataclass(frozen=True, slots=True)
class SignedMessage:
    sender: str
    seq: int
    body: dict
    signature: bytes

    def __post_init__(self) -> None:
        if not isinstance(self.sender, str):
            raise TypeError("sender must be str")
        if isinstance(self.seq, bool) or not isinstance(self.seq, int) or self.seq < 1:
            raise ValueError("seq must be a positive int")
        if not isinstance(self.body, dict):
            raise TypeError("body must be a dict")
        if not isinstance(self.signature, bytes):
            raise TypeError("signature must be bytes")

    @property
    def payload(self) -> bytes:
        return _payload(self.sender, self.seq, self.body)

    def to_wire(self) -> dict:
        return {
            "sender": self.sender,
            "seq": self.seq,
            "body": self.body,
            "signature": base64.b64encode(self.signature).decode("ascii"),
        }

    @classmethod
    def from_wire(cls, data: dict) -> SignedMessage:
        try:
            signature = base64.b64decode(data["signature"], validate=True)
            return cls(
                sender=str(data["sender"]),
                seq=int(data["seq"]),
                body=dict(data["body"]),
                signature=signature,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise MessageError(f"malformed message: {exc}") from exc


def sign_message(identity, body: dict, seq: int) -> SignedMessage:
    """Sign ``body`` with the node identity."""
    sender = identity.node_id
    return SignedMessage(
        sender=sender, seq=seq, body=body, signature=identity.sign(_payload(sender, seq, body))
    )


def verify_message(message: SignedMessage) -> None:
    """Raise :class:`MessageError` unless the sender's signature is valid."""
    try:
        did = DID.parse(message.sender)
    except DIDError as exc:
        raise MessageError(f"sender is not a DID: {message.sender!r}") from exc
    if not did.is_key():
        raise MessageError("only did:key senders can sign")
    if not did.verify(message.payload, message.signature):
        raise MessageError(f"bad signature from {message.sender}")


class ReplayGuard:
    """Per-sender monotonic sequence enforcement."""

    __slots__ = ("_last",)

    def __init__(self) -> None:
        self._last: dict[str, int] = {}

    def last_seq(self, sender: str) -> int:
        return self._last.get(sender, 0)

    def accept(self, sender: str, seq: int) -> None:
        """Raise unless ``seq`` is strictly greater than the last one seen."""
        previous = self._last.get(sender, 0)
        if seq <= previous:
            raise MessageError(
                f"replayed message from {sender}: seq {seq} <= {previous}"
            )
        self._last[sender] = seq
