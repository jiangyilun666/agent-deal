"""Span tracing with W3C Trace Context ids.

The engine must not introduce randomness into persisted events, so the default
tracer derives ``trace_id`` / ``span_id`` from the command id: the same command
replayed produces the same ids, which keeps ``state_hash`` reproducible.  A
real deployment swaps in a tracer backed by the OpenTelemetry SDK; the engine
only depends on the :class:`Tracer` protocol.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable

from agent_deal.events.envelope import SPAN_ID_HEX_LEN, TRACE_ID_HEX_LEN
from agent_deal.hashing import sha256_hex

__all__ = ["DeterministicTracer", "Span", "Tracer"]


@dataclass(frozen=True, slots=True)
class Span:
    """One unit of traced work.  Ids are W3C Trace Context hex strings."""

    trace_id: str
    span_id: str
    name: str
    parent_span_id: str = ""
    started_at: datetime | None = None
    attributes: tuple[tuple[str, str], ...] = field(default_factory=tuple)


@runtime_checkable
class Tracer(Protocol):
    """Anything that can open a span for a named operation."""

    def start_span(
        self, name: str, *, parent: Span | None = None, seed: str = ""
    ) -> Span:
        ...


class DeterministicTracer:
    """Derive trace/span ids from ``seed`` + ``name``: no randomness, no clock."""

    __slots__ = ()

    def start_span(self, name: str, *, parent: Span | None = None, seed: str = "") -> Span:
        if parent is not None:
            trace_id = parent.trace_id
            parent_span_id = parent.span_id
        else:
            trace_id = sha256_hex(f"trace:{seed}".encode())[:TRACE_ID_HEX_LEN]
            parent_span_id = ""
        span_id = sha256_hex(f"span:{trace_id}:{name}".encode())[:SPAN_ID_HEX_LEN]
        return Span(
            trace_id=trace_id,
            span_id=span_id,
            name=name,
            parent_span_id=parent_span_id,
        )
