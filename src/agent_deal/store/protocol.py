"""Storage contracts.

The store persists what a command produced; it does **not** enforce the state
machine.  ``machine.replay`` is the thing that judges legality, because the same
event log must be interpretable by an auditor without trusting the writer.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from agent_deal.events.envelope import EventDraft, TradeEvent
from agent_deal.models.state import TradeView

__all__ = [
    "AppendRequest",
    "ChainVerification",
    "CommandRecord",
    "TradeStore",
]


@dataclass(frozen=True, slots=True)
class AppendRequest:
    """One event to append, plus the idempotency and concurrency controls."""

    draft: EventDraft
    idempotency_key: str
    expected_version: int | None = None


@dataclass(frozen=True, slots=True)
class CommandRecord:
    """The stored outcome of one command (one idempotency key)."""

    command_id: str
    trade_id: str
    idempotency_key: str
    fingerprint: str
    event_ids: tuple[str, ...]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ChainVerification:
    """Result of re-walking the hash chain of one trade.

    ``broken_at_seq`` is the first event that does not line up; ``reason`` is
    one of ``seq_gap``, ``prev_hash_mismatch``, ``hash_mismatch``,
    ``payload_undecodable``.
    """

    ok: bool
    broken_at_seq: int | None = None
    reason: str | None = None


@runtime_checkable
class TradeStore(Protocol):
    """Persistence for one append-only stream per trade."""

    def append_event(
        self,
        draft: EventDraft,
        idempotency_key: str,
        expected_version: int | None = None,
    ) -> TradeEvent:
        """Append one event; a repeat of the same command returns the stored one."""
        ...

    def append_events(self, requests: Sequence[AppendRequest]) -> list[TradeEvent]:
        """Append a batch atomically; any failure rolls the whole batch back."""
        ...

    def load_events(self, trade_id: str, until_seq: int | None = None) -> list[TradeEvent]:
        """Read a trade's events in ``seq`` order."""
        ...

    def verify_chain(self, trade_id: str) -> ChainVerification:
        """Recompute the hash chain from raw rows, without decoding payloads."""
        ...

    def replay(self, trade_id: str, until_seq: int | None = None) -> TradeView:
        """Load and replay the trade (delegates to ``machine.replay``)."""
        ...

    def list_trades(self) -> list[str]:
        """Return every trade id in insertion order."""
        ...

    def close(self) -> None:
        """Release the underlying connection."""
        ...
