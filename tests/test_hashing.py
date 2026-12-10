"""P0: sha256_hex and event_hash are deterministic and shape-checked."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

import pytest

from agent_deal import (
    EVENT_HASH_DOMAIN,
    GENESIS_PREV_HASH,
    HashingError,
    event_hash,
    is_hex_digest,
    sha256_hex,
)

# Known-answer vectors, so the digest is pinned to the real algorithm.
SHA256_EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
SHA256_ABC = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


_BUYER_DID = "did:key:z6MkomENxW5fgjs2vZoUbYmqPcPiUF4abFGTtuKqJ5eerbB9"
_SELLER_DID = "did:key:z6MkjvmQkbd8bo8ofJsGUdw3CDNey6Q2ZPhfhV7fApi4Rfww"

def _envelope(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "event_id": "evt_0000000000000001",
        "trade_id": "trd_0000000000000001",
        "seq": 1,
        "type": "TradeProposed",
        "prev_hash": GENESIS_PREV_HASH,
        "payload": {"currency": "USD", "minor": 12000},
        "actor": {"did": _BUYER_DID, "role": "BUYER"},
        "occurred_at": "2026-01-01T00:00:00.000000Z",
    }
    base.update(overrides)
    return base


def test_sha256_known_vectors() -> None:
    assert sha256_hex(b"") == SHA256_EMPTY
    assert sha256_hex(b"abc") == SHA256_ABC


def test_sha256_rejects_str_instead_of_encoding_it() -> None:
    with pytest.raises(TypeError):
        sha256_hex("abc")  # type: ignore[arg-type]


def test_genesis_constant_is_64_zeroes() -> None:
    assert GENESIS_PREV_HASH == "0" * 64
    assert is_hex_digest(GENESIS_PREV_HASH)


def test_event_hash_shape() -> None:
    digest = event_hash(_envelope())
    assert is_hex_digest(digest)
    assert digest == digest.lower()


def test_event_hash_is_deterministic() -> None:
    assert event_hash(_envelope()) == event_hash(_envelope())


def test_key_order_does_not_change_the_hash() -> None:
    reordered: dict[str, Any] = {
        "prev_hash": GENESIS_PREV_HASH,
        "type": "TradeProposed",
        "payload": {"minor": 12000, "currency": "USD"},
        "actor": {"role": "BUYER", "did": _BUYER_DID},
        "occurred_at": "2026-01-01T00:00:00.000000Z",
        "seq": 1,
        "trade_id": "trd_0000000000000001",
        "event_id": "evt_0000000000000001",
    }
    assert event_hash(reordered) == event_hash(_envelope())


def test_payload_change_changes_the_hash() -> None:
    assert event_hash(_envelope(payload={"currency": "USD", "minor": 12001})) != event_hash(
        _envelope()
    )


def test_prev_hash_change_changes_the_hash() -> None:
    other = event_hash(_envelope(prev_hash="a" * 64))
    assert other != event_hash(_envelope())


def test_missing_prev_hash_is_rejected() -> None:
    envelope = _envelope()
    del envelope["prev_hash"]
    with pytest.raises(HashingError, match="prev_hash"):
        event_hash(envelope)


@pytest.mark.parametrize(
    "bad_prev",
    [
        "abc",
        "0" * 63,
        "0" * 65,
        "Z" * 64,
        "A" * 64,  # uppercase hex is rejected (must be lowercase)
        GENESIS_PREV_HASH + "\n",
        None,
        123,
        b"0" * 64,
    ],
)
def test_malformed_prev_hash_is_rejected(bad_prev: object) -> None:
    with pytest.raises(HashingError):
        event_hash(_envelope(prev_hash=bad_prev))


def test_non_mapping_envelope_is_rejected() -> None:
    with pytest.raises(HashingError, match="mapping"):
        event_hash(["not", "a", "mapping"])  # type: ignore[arg-type]


def test_input_envelope_is_not_mutated() -> None:
    envelope = _envelope()
    before = copy.deepcopy(envelope)
    event_hash(envelope)
    assert envelope == before


def test_domain_tag_is_versioned_and_bytes() -> None:
    assert EVENT_HASH_DOMAIN == b"agent-deal/event/v1"


def test_hash_matches_a_hand_rolled_computation() -> None:
    # Pins the exact wire layout from DESIGN.md:
    #   sha256(domain ‖ prev_hash ‖ canonical_json(envelope))
    import hashlib

    from agent_deal import canonical_json

    envelope = _envelope()
    expected = hashlib.sha256(
        b"agent-deal/event/v1" + GENESIS_PREV_HASH.encode("ascii") + canonical_json(envelope)
    ).hexdigest()
    assert event_hash(envelope) == expected


def test_event_hash_accepts_a_mapping_subclass() -> None:
    from types import MappingProxyType

    proxied: Mapping[str, Any] = MappingProxyType(_envelope())
    assert event_hash(proxied) == event_hash(_envelope())
