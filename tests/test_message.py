"""T-MESSAGE: signed gossip messages, tamper-evidence and anti-replay."""

from __future__ import annotations

import pytest

from agent_deal.net import (
    MessageError,
    NodeIdentity,
    ReplayGuard,
    SignedMessage,
    sign_message,
    verify_message,
)


def test_sign_and_verify() -> None:
    identity = NodeIdentity.generate()
    message = sign_message(identity, {"type": "ping"}, 1)
    verify_message(message)
    assert message.sender == identity.node_id
    assert SignedMessage.from_wire(message.to_wire()) == message


def test_tampered_body_is_rejected() -> None:
    identity = NodeIdentity.generate()
    message = sign_message(identity, {"type": "ping"}, 1)
    forged = SignedMessage(
        sender=message.sender, seq=message.seq,
        body={"type": "fund"}, signature=message.signature,
    )
    with pytest.raises(MessageError):
        verify_message(forged)


def test_wrong_sender_is_rejected() -> None:
    a, b = NodeIdentity.generate(), NodeIdentity.generate()
    message = sign_message(a, {"type": "ping"}, 1)
    forged = SignedMessage(
        sender=b.node_id, seq=1, body=message.body, signature=message.signature
    )
    with pytest.raises(MessageError):
        verify_message(forged)


def test_replay_guard_rejects_old_sequences() -> None:
    guard = ReplayGuard()
    guard.accept("did:key:x", 1)
    with pytest.raises(MessageError):
        guard.accept("did:key:x", 1)
    with pytest.raises(MessageError):
        guard.accept("did:key:x", 0)
    guard.accept("did:key:x", 2)
    assert guard.last_seq("did:key:x") == 2


def test_malformed_wire_rejected() -> None:
    with pytest.raises(MessageError):
        SignedMessage.from_wire({"sender": "x"})
