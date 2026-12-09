"""The storage interface every backend implements.

``SqliteStore`` and ``FileStore`` both satisfy this protocol structurally; the
async micro-kernel depends only on this surface, so a Redis/Kafka adapter drops
in without touching the domain core.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from agent_deal.events.envelope import EventDraft, TradeEvent
from agent_deal.models.state import TradeView
from agent_deal.store.protocol import AppendRequest, ChainVerification, CommandRecord

__all__ = ["AbstractTradeStore"]


@runtime_checkable
class AbstractTradeStore(Protocol):
    """Append-only event log with idempotency + optimistic concurrency."""

    def append_event(
        self,
        draft: EventDraft,
        idempotency_key: str,
        expected_version: int | None = None,
    ) -> TradeEvent:
        ...

    def append_events(self, requests: Sequence[AppendRequest]) -> list[TradeEvent]:
        ...

    def load_events(self, trade_id: str, until_seq: int | None = None) -> list[TradeEvent]:
        ...

    def verify_chain(self, trade_id: str) -> ChainVerification:
        ...

    def replay(self, trade_id: str, until_seq: int | None = None) -> TradeView:
        ...

    def list_trades(self) -> list[str]:
        ...

    def read_command(self, trade_id: str, idempotency_key: str) -> CommandRecord | None:
        ...

    def close(self) -> None:
        ...
