"""T-DID: W3C DID parsing and strict validation."""

from __future__ import annotations

import pytest

from agent_deal import DID, DIDError

VALID_KEY = "did:key:z6MkomENxW5fgjs2vZoUbYmqPcPiUF4abFGTtuKqJ5eerbB9"


def test_parse_valid_did_key() -> None:
    did = DID.parse(VALID_KEY)
    assert did.method == "key"
    assert did.is_key()
    assert not did.is_web()
    assert str(did) == VALID_KEY


def test_parse_valid_did_web() -> None:
    did = DID.parse("did:web:example.com:user:alice")
    assert did.method == "web"
    assert did.is_web()
    assert str(did) == "did:web:example.com:user:alice"


def test_parse_valid_did_web_with_port() -> None:
    assert str(DID.parse("did:web:example.com:8080")) == "did:web:example.com:8080"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "did:key",
        "did:key:",
        "did:key:z0invalid",
        "did:key:z6Mk",
        "did:key:z" + "1" * 60,
        "did:web:",
        "did:web:Example.com",
        "did:web:example",
        "did:web:example.com..x",
        "did:web:example.com:..",
        "did:example:123",
        "agent://buyer",
        "DID:key:z6Mk",
    ],
)
def test_rejects_invalid(raw: str) -> None:
    with pytest.raises(DIDError):
        DID.parse(raw)


@pytest.mark.parametrize("raw", [None, 123, b"did:key:z"])
def test_rejects_non_text(raw: object) -> None:
    with pytest.raises(DIDError):
        DID.parse(raw)


def test_from_key_round_trips() -> None:
    first = DID.from_key(bytes(range(32)))
    second = DID.from_key(bytes(range(32)))
    assert str(first) == str(second)
    assert first.method == "key"
    assert DID.parse(str(first)) == first


def test_from_key_requires_32_bytes() -> None:
    with pytest.raises(DIDError):
        DID.from_key(b"short")
