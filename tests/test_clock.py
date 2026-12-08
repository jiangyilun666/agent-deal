"""P0: clocks are injectable and FakeClock only moves when told to."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from agent_deal import DEFAULT_FAKE_START, Clock, FakeClock, SystemClock


def test_system_clock_returns_aware_utc() -> None:
    now = SystemClock().now()
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)
    assert now.tzinfo is UTC


def test_fake_clock_default_start_is_fixed() -> None:
    assert FakeClock().now() == DEFAULT_FAKE_START
    assert FakeClock().now() == FakeClock().now()


def test_fake_clock_does_not_advance_by_itself() -> None:
    clock = FakeClock()
    first = clock.now()
    assert clock.now() == first


def test_fake_clock_advance_returns_new_instant() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    clock = FakeClock(start)
    after = clock.advance(timedelta(hours=24))
    assert after == start + timedelta(hours=24)
    assert clock.now() == after


def test_fake_clock_advances_accumulate() -> None:
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    clock.advance(timedelta(hours=1))
    clock.advance(timedelta(minutes=30))
    assert clock.now() == datetime(2026, 1, 1, 1, 30, tzinfo=UTC)


def test_fake_clock_set_jumps_to_absolute_instant() -> None:
    clock = FakeClock()
    target = datetime(2027, 6, 1, 12, 0, tzinfo=UTC)
    assert clock.set(target) == target
    assert clock.now() == target


def test_naive_datetime_is_rejected() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        FakeClock(datetime(2026, 1, 1))


def test_naive_datetime_is_rejected_by_set() -> None:
    clock = FakeClock()
    with pytest.raises(ValueError, match="timezone-aware"):
        clock.set(datetime(2026, 1, 1))


def test_non_timedelta_advance_is_rejected() -> None:
    clock = FakeClock()
    with pytest.raises(TypeError):
        clock.advance(24)  # type: ignore[arg-type]


def test_non_utc_aware_input_is_normalised_to_utc() -> None:
    shanghai = timezone(timedelta(hours=8))
    clock = FakeClock(datetime(2026, 1, 1, 8, 0, tzinfo=shanghai))
    assert clock.now() == datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    assert clock.now().utcoffset() == timedelta(0)


@pytest.mark.parametrize("clock", [SystemClock(), FakeClock()])
def test_both_implementations_satisfy_the_protocol(clock: object) -> None:
    # Clock is a runtime_checkable Protocol, so structural typing is verifiable.
    assert isinstance(clock, Clock)
    assert isinstance(clock.now(), datetime)
