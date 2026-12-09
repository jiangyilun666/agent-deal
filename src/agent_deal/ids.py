"""Event identifiers.

Ids are prefixed (``evt_``) and time-ordered (UUIDv7), so an event log sorts by
creation time before the store assigns a global sequence number, and two events
created in different processes still order sensibly.

``uuid7()`` is implemented here instead of pulling a dependency: the layout is
fixed (48-bit milliseconds, 4-bit version, 12-bit counter, 2-bit variant,
62-bit randomness) and the counter keeps ids strictly increasing even when the
clock stands still or jumps backwards inside one process.
"""

from __future__ import annotations

import os
import time
import uuid
from typing import Protocol, runtime_checkable

__all__ = [
    "EVENT_ID_PREFIX",
    "DeterministicIdGenerator",
    "EventIdGenerator",
    "Uuid7EventIdGenerator",
    "uuid7",
]

EVENT_ID_PREFIX = "evt_"

_RAND_A_BITS = 12
_RAND_A_MASK = (1 << _RAND_A_BITS) - 1
_RAND_B_BITS = 62
_RAND_B_MASK = (1 << _RAND_B_BITS) - 1

_last_ms = -1
_counter = 0


def uuid7() -> uuid.UUID:
    """Return a time-ordered UUID (RFC 9562 version 7).

    Strictly increasing within this process: same millisecond increments the
    12-bit counter, a non-increasing clock keeps the last millisecond instead
    of going backwards.
    """
    global _last_ms, _counter

    now_ms = time.time_ns() // 1_000_000
    if now_ms > _last_ms:
        _last_ms = now_ms
        _counter = 0
    else:
        _counter += 1
        if _counter > _RAND_A_MASK:
            # Counter exhausted inside the millisecond: borrow from the next one.
            _last_ms += 1
            _counter = 0
        now_ms = _last_ms

    value = (now_ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= (_counter & _RAND_A_MASK) << 64
    value |= 0b10 << 62
    value |= int.from_bytes(os.urandom(8), "big") & _RAND_B_MASK
    return uuid.UUID(int=value)


@runtime_checkable
class EventIdGenerator(Protocol):
    """Anything that can mint an event id for a trade."""

    def new_event_id(self, trade_id: str) -> str:
        """Return a fresh id, unique across the whole store."""
        ...


class Uuid7EventIdGenerator:
    """Production generator: ``evt_`` + UUIDv7."""

    __slots__ = ()

    def new_event_id(self, trade_id: str) -> str:
        del trade_id  # the id does not need to embed the trade
        return EVENT_ID_PREFIX + str(uuid7())


class DeterministicIdGenerator:
    """Test generator: ``evt_test_<n>`` with ``n`` a generator-local counter.

    The counter is global to the instance rather than per trade, because
    ``events.event_id`` is globally ``UNIQUE``: a per-trade counter would
    collide as soon as one store holds two trades.  ``start`` lets a fresh
    generator resume after an existing store (a CLI process that reopens the
    database must not re-mint ids the previous process already used).
    """

    __slots__ = ("_counter",)

    def __init__(self, start: int = 0) -> None:
        self._counter = start

    def new_event_id(self, trade_id: str) -> str:
        del trade_id
        self._counter += 1
        return f"{EVENT_ID_PREFIX}test_{self._counter}"
