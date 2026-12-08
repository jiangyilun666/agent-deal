"""Injectable clocks.

Time is a dependency, not an ambient fact.  Replay code must never read the wall
clock (that is what makes ``replay()`` deterministic); only commands may consult
an injected :class:`Clock`, and they must write the resulting absolute deadline
into the event payload.

``FakeClock`` is the test double: it never moves on its own, so a dispute window
can be tested at ``deadline - 1µs`` and ``deadline + 1µs`` without sleeping.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable

__all__ = ["Clock", "DEFAULT_FAKE_START", "FakeClock", "SystemClock"]

#: Fixed, timezone-aware starting point so that ``FakeClock()`` is reproducible
#: across processes and machines.
DEFAULT_FAKE_START = datetime(2024, 1, 1, tzinfo=UTC)


@runtime_checkable
class Clock(Protocol):
    """Anything that can report the current instant as an aware UTC datetime."""

    def now(self) -> datetime:
        """Return the current instant."""
        ...


class SystemClock:
    """Real wall clock. The only implementation that may be used in production."""

    __slots__ = ()

    def now(self) -> datetime:
        return datetime.now(UTC)


class FakeClock:
    """Deterministic clock that only moves when told to.

    >>> from datetime import UTC, datetime, timedelta
    >>> clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    >>> clock.now().isoformat()
    '2026-01-01T00:00:00+00:00'
    >>> clock.advance(timedelta(days=1)).isoformat()
    '2026-01-02T00:00:00+00:00'
    """

    __slots__ = ("_now",)

    def __init__(self, start: datetime | None = None) -> None:
        self._now = (
            _require_aware_utc(start) if start is not None else DEFAULT_FAKE_START
        )

    def now(self) -> datetime:
        return self._now

    def set(self, value: datetime) -> datetime:
        """Jump to an absolute instant and return it."""
        self._now = _require_aware_utc(value)
        return self._now

    def advance(self, delta: timedelta) -> datetime:
        """Move forward (or backward) by ``delta`` and return the new instant.

        Backwards jumps are allowed here because tests need them; the engine
        guards against clock regression on its own (P5).
        """
        if not isinstance(delta, timedelta):
            raise TypeError(f"advance() expects timedelta, got {type(delta).__name__}")
        self._now = self._now + delta
        return self._now


def _require_aware_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"expected datetime, got {type(value).__name__}")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("clock instants must be timezone-aware; naive datetimes are rejected")
    return value.astimezone(UTC)
