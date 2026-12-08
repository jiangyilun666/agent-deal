"""T-ID: id generation (UUIDv7 ordering, prefix, deterministic test ids)."""

from __future__ import annotations

import uuid

import pytest

from agent_deal import ids as ids_module
from agent_deal.ids import (
    EVENT_ID_PREFIX,
    DeterministicIdGenerator,
    EventIdGenerator,
    Uuid7EventIdGenerator,
    uuid7,
)


def test_uuid7_has_version_and_variant_bits() -> None:
    value = uuid7()
    assert value.version == 7
    assert value.variant == uuid.RFC_4122


def test_uuid7_is_lexicographically_monotonic() -> None:
    ids = [str(uuid7()) for _ in range(500)]
    assert ids == sorted(ids)
    assert len(set(ids)) == 500


def test_uuid7_stays_monotonic_when_the_clock_stands_still(monkeypatch: pytest.MonkeyPatch) -> None:
    frozen = 1_800_000_000_000_000_000
    monkeypatch.setattr(ids_module.time, "time_ns", lambda: frozen)
    ids = [str(uuid7()) for _ in range(200)]
    assert ids == sorted(ids)
    assert len(set(ids)) == 200


def test_uuid7_keeps_ordering_when_the_clock_goes_backwards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stamps = iter([1_800_000_000_000_000_000, 1_700_000_000_000_000_000])
    monkeypatch.setattr(ids_module.time, "time_ns", lambda: next(stamps))
    first = uuid7()
    second = uuid7()
    assert str(second) > str(first)


def test_uuid7_prefix_and_shape() -> None:
    generator = Uuid7EventIdGenerator()
    event_id = generator.new_event_id("trd_1")
    assert event_id.startswith(EVENT_ID_PREFIX)
    raw = event_id[len(EVENT_ID_PREFIX) :]
    assert uuid.UUID(raw).version == 7


def test_generators_satisfy_the_protocol() -> None:
    assert isinstance(Uuid7EventIdGenerator(), EventIdGenerator)
    assert isinstance(DeterministicIdGenerator(), EventIdGenerator)


def test_deterministic_generator_is_reproducible() -> None:
    left = DeterministicIdGenerator()
    right = DeterministicIdGenerator()
    sequence_left = [left.new_event_id("trd_1") for _ in range(5)]
    sequence_right = [right.new_event_id("trd_1") for _ in range(5)]
    assert sequence_left == sequence_right
    assert sequence_left == [f"evt_test_{n}" for n in range(1, 6)]


def test_deterministic_generator_is_unique_across_trades() -> None:
    generator = DeterministicIdGenerator()
    ids = {generator.new_event_id(f"trd_{n}") for n in range(1, 6)}
    assert len(ids) == 5
