"""Shared helpers for the P2 store suites."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from agent_deal.clock import FakeClock
from agent_deal.events import EventDraft, TradeEvent
from agent_deal.ids import DeterministicIdGenerator
from agent_deal.store import AppendRequest, SqliteStore
from tests.factories import NOW, TRADE_ID, happy_path_steps, make_draft


def open_store(
    path: str | Path = ":memory:",
    *,
    start: datetime = NOW,
) -> tuple[SqliteStore, FakeClock, DeterministicIdGenerator]:
    clock = FakeClock(start)
    ids = DeterministicIdGenerator()
    store = SqliteStore(path, clock=clock, id_generator=ids)
    return store, clock, ids


def happy_drafts(trade_id: str = TRADE_ID) -> list[EventDraft]:
    return [
        make_draft(seq=index, payload=payload, actor=actor, trade_id=trade_id)
        for index, (payload, actor) in enumerate(happy_path_steps(), start=1)
    ]


def append_all(
    store: SqliteStore,
    drafts: list[EventDraft],
    *,
    prefix: str = "k",
) -> list[TradeEvent]:
    return [
        store.append_event(draft, f"{prefix}{index}")
        for index, draft in enumerate(drafts, start=1)
    ]


def requests_for(
    drafts: list[EventDraft],
    *,
    prefix: str = "k",
) -> list[AppendRequest]:
    return [
        AppendRequest(draft=draft, idempotency_key=f"{prefix}{index}")
        for index, draft in enumerate(drafts, start=1)
    ]


def draft_at(
    seconds: int,
    *,
    seq: int = 1,
    trade_id: str = TRADE_ID,
) -> EventDraft:
    """A proposed-trade draft stamped at NOW + ``seconds`` (the store overrides it)."""
    from tests.factories import proposed_payload

    return make_draft(
        seq=seq,
        payload=proposed_payload(),
        created_at=NOW + timedelta(seconds=seconds),
        trade_id=trade_id,
    )
