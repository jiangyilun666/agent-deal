"""T-STORE: round trip, schema mapping, atomicity, truncation, replay, chain."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from agent_deal import (
    ConcurrencyError,
    EventStreamError,
    IdempotencyConflict,
    StoreError,
    TradeStatus,
)
from agent_deal.canonical import canonical_json, from_canonical_json
from agent_deal.events import TradeEvent
from agent_deal.hashing import GENESIS_PREV_HASH
from agent_deal.machine import replay as replay_events
from agent_deal.store import AppendRequest, SqliteStore, TradeStore
from tests.factories import TRADE_ID
from tests.store_helpers import append_all, draft_at, happy_drafts, open_store, requests_for

ENVELOPE_FIELDS = frozenset(
    {
        "event_id",
        "trade_id",
        "seq",
        "event_type",
        "actor",
        "payload",
        "created_at",
        "command_id",
        "trace_id",
        "span_id",
        "prev_hash",
        "schema_version",
        "hash",
        "global_seq",
    }
)
EVENT_COLUMNS = frozenset(
    {
        "seq",
        "global_seq",
        "trade_id",
        "event_id",
        "event_type",
        "schema_version",
        "prev_hash",
        "hash",
        "canonical_payload",
        "created_at",
        "command_id",
        "trace_id",
        "span_id",
    }
)


# --- T-STORE-01: round trip ----------------------------------------------


def test_round_trip_keeps_every_field(tmp_path: Path) -> None:
    store, _, _ = open_store(tmp_path / "roundtrip.db")
    appended = append_all(store, happy_drafts())
    loaded = store.load_events(TRADE_ID)

    assert [event.to_dict() for event in loaded] == [event.to_dict() for event in appended]
    for event, original in zip(loaded, appended, strict=True):
        assert TradeEvent.from_dict(event.to_dict()) == event
        assert event.global_seq == original.global_seq
    store.close()


# --- T-STORE-02: DB row <-> envelope mapping -----------------------------


def test_row_and_envelope_map_one_to_one(tmp_path: Path) -> None:
    path = tmp_path / "mapping.db"
    store, _, _ = open_store(path)
    event = append_all(store, happy_drafts())[0]
    store.close()

    conn = sqlite3.connect(str(path))
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(events)")]
        row = conn.execute("SELECT * FROM events WHERE seq = 1").fetchone()
        mapping = dict(zip(columns, row, strict=False))
        decoded = from_canonical_json(mapping["canonical_payload"])
    finally:
        conn.close()

    assert set(columns) == EVENT_COLUMNS
    assert set(event.to_dict()) == ENVELOPE_FIELDS
    # actor + payload live inside canonical_payload; hash + global_seq are columns.
    assert set(decoded) == ENVELOPE_FIELDS - {"hash", "global_seq", "trace_id", "span_id"}

    assert decoded["event_id"] == mapping["event_id"] == event.event_id
    assert decoded["seq"] == mapping["seq"] == event.seq
    assert decoded["trade_id"] == mapping["trade_id"] == event.trade_id
    assert decoded["prev_hash"] == mapping["prev_hash"] == GENESIS_PREV_HASH
    assert decoded["created_at"] == mapping["created_at"]
    assert mapping["hash"] == event.hash
    assert mapping["global_seq"] == event.global_seq
    assert mapping["canonical_payload"] == canonical_json(event.hashable_envelope())


# --- T-STORE-03: batch atomicity -----------------------------------------


def test_batch_rolls_back_when_a_later_request_conflicts() -> None:
    store, _, _ = open_store()
    good = draft_at(0)
    conflicting = AppendRequest(draft=happy_drafts()[2], idempotency_key="k1")
    with pytest.raises(IdempotencyConflict):
        store.append_events([AppendRequest(good, "k1"), conflicting])
    assert store.load_events(TRADE_ID) == []
    assert store.list_commands(TRADE_ID) == []
    store.close()


def test_batch_rolls_back_when_a_later_request_fails_concurrency() -> None:
    store, _, _ = open_store()
    drafts = happy_drafts()
    with pytest.raises(ConcurrencyError):
        store.append_events(
            [
                AppendRequest(drafts[0], "k1"),
                AppendRequest(drafts[1], "k2", expected_version=99),
            ]
        )
    assert store.load_events(TRADE_ID) == []
    assert store.list_commands(TRADE_ID) == []
    store.close()


# --- T-STORE-04: until_seq -----------------------------------------------


def test_until_seq_truncates_the_stream() -> None:
    store, _, _ = open_store()
    append_all(store, happy_drafts())

    assert [event.seq for event in store.load_events(TRADE_ID, until_seq=3)] == [1, 2, 3]
    assert len(store.load_events(TRADE_ID, until_seq=999)) == 6
    with pytest.raises(ValueError, match="until_seq"):
        store.load_events(TRADE_ID, until_seq=0)
    store.close()


def test_unknown_trade_is_empty_but_healthy() -> None:
    store, _, _ = open_store()
    assert store.load_events("trd_missing") == []
    assert store.verify_chain("trd_missing").ok is True
    with pytest.raises(EventStreamError, match="empty"):
        store.replay("trd_missing")
    store.close()


# --- T-STORE-05: replay parity -------------------------------------------


def test_loaded_events_replay_like_in_memory_events() -> None:
    store, _, _ = open_store()
    appended = append_all(store, happy_drafts())

    from_db = store.replay(TRADE_ID)
    from_memory = replay_events(appended)
    assert from_db == from_memory
    assert from_db.state_hash == from_memory.state_hash
    assert from_db.status is TradeStatus.SETTLED
    store.close()


# --- T-STORE-06: chain ----------------------------------------------------


def test_verify_chain_accepts_a_healthy_stream() -> None:
    store, _, _ = open_store()
    append_all(store, happy_drafts())
    result = store.verify_chain(TRADE_ID)
    assert result.ok is True
    assert result.broken_at_seq is None
    assert result.reason is None
    store.close()


def test_global_seq_is_not_part_of_the_hash(tmp_path: Path) -> None:
    path = tmp_path / "globalseq.db"
    store, _, _ = open_store(path)
    append_all(store, happy_drafts()[:2])
    store.close()

    conn = sqlite3.connect(str(path))
    try:
        conn.execute("UPDATE events SET global_seq = 999 WHERE seq = 2")
        conn.commit()
    finally:
        conn.close()

    reopened = SqliteStore(path)
    assert reopened.verify_chain(TRADE_ID).ok is True
    assert reopened.load_events(TRADE_ID)[1].global_seq == 999
    reopened.close()


# --- store semantics ------------------------------------------------------


def test_store_assigns_ids_timestamps_and_chain_links() -> None:
    store, clock, _ = open_store()
    draft = draft_at(3600, seq=7)  # bogus timestamp and seq in the draft
    event = store.append_event(draft, "k1")

    assert event.seq == 1
    assert event.created_at == clock.now()
    assert event.created_at != draft.created_at
    assert event.event_id == "evt_test_1"
    assert event.prev_hash == GENESIS_PREV_HASH
    store.close()


def test_wal_mode_is_enabled_for_files(tmp_path: Path) -> None:
    path = tmp_path / "wal.db"
    SqliteStore(path).close()
    conn = sqlite3.connect(str(path))
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()
    assert str(mode).lower() == "wal"


def test_empty_batch_is_a_noop() -> None:
    store, _, _ = open_store()
    assert store.append_events([]) == []
    store.close()


def test_append_is_not_reentrant() -> None:
    store, _, _ = open_store()
    store._in_transaction = True
    try:
        with pytest.raises(StoreError, match="re-entrant"):
            store.append_events([AppendRequest(draft_at(0), "k1")])
    finally:
        store._in_transaction = False
    store.close()


def test_invalid_idempotency_keys_are_rejected() -> None:
    store, _, _ = open_store()
    with pytest.raises(ValueError, match="empty"):
        store.append_event(draft_at(0), "")
    with pytest.raises(TypeError):
        store.append_event(draft_at(0), 123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="at most"):
        store.append_event(draft_at(0), "x" * 129)
    store.close()


def test_invalid_trade_ids_are_rejected() -> None:
    store, _, _ = open_store()
    with pytest.raises(ValueError):
        store.load_events("")
    with pytest.raises(TypeError):
        store.load_events(123)  # type: ignore[arg-type]
    store.close()


def test_store_satisfies_the_protocol() -> None:
    store, _, _ = open_store()
    assert isinstance(store, TradeStore)
    store.close()


def test_context_manager_closes_the_store(tmp_path: Path) -> None:
    with SqliteStore(tmp_path / "ctx.db") as store:
        store.append_event(draft_at(0), "k1")
    with pytest.raises(sqlite3.ProgrammingError):
        store.load_events(TRADE_ID)


def test_inconsistent_trade_state_is_detected(tmp_path: Path) -> None:
    path = tmp_path / "inconsistent.db"
    store, _, _ = open_store(path)
    store.append_event(draft_at(0), "k1")
    store.close()

    conn = sqlite3.connect(str(path))
    try:
        conn.execute("UPDATE trades SET current_version = 5 WHERE trade_id = ?", (TRADE_ID,))
        conn.commit()
    finally:
        conn.close()

    reopened = SqliteStore(path)
    with pytest.raises(StoreError, match="inconsistent"):
        reopened.append_event(happy_drafts()[1], "k2")
    reopened.close()


def test_command_log_pointing_at_a_missing_event_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "missing-event.db"
    store, _, _ = open_store(path)
    store.append_event(draft_at(0), "k1")
    store.close()

    conn = sqlite3.connect(str(path))
    try:
        conn.execute("DELETE FROM events")
        conn.commit()
    finally:
        conn.close()

    reopened = SqliteStore(path)
    with pytest.raises(StoreError, match="missing event"):
        reopened.append_event(draft_at(0), "k1")
    reopened.close()


def test_path_property_reports_the_backing_store() -> None:
    store, _, _ = open_store()
    assert store.path == ":memory:"
    store.close()


def test_read_command_returns_none_for_an_unknown_key() -> None:
    store, _, _ = open_store()
    assert store.read_command(TRADE_ID, "never-used") is None
    assert store.list_commands(TRADE_ID) == []
    store.close()


def test_requests_helper_builds_batches() -> None:
    store, _, _ = open_store()
    events = store.append_events(requests_for(happy_drafts()[:2], prefix="batch"))
    assert [event.seq for event in events] == [1, 2]
    store.close()
