"""T-CRASH: a failed transaction must leave nothing behind."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from agent_deal.events import TradeEvent
from agent_deal.store import AppendRequest, SqliteStore
from tests.factories import NOW, TRADE_ID, proposed_payload
from tests.store_helpers import append_all, happy_drafts, open_store


def test_failed_second_append_rolls_back_the_whole_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "crash.db"
    store, _, _ = open_store(path)
    drafts = happy_drafts()[:2]

    original = store._append_locked
    calls = {"count": 0}

    def explode_on_second(request: AppendRequest) -> TradeEvent:
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("simulated crash mid-batch")
        return original(request)

    monkeypatch.setattr(store, "_append_locked", explode_on_second)
    with pytest.raises(RuntimeError, match="simulated crash"):
        store.append_events([AppendRequest(drafts[0], "k1"), AppendRequest(drafts[1], "k2")])
    store.close()

    reopened = SqliteStore(path)
    try:
        assert reopened.load_events(TRADE_ID) == []
        assert reopened.list_commands(TRADE_ID) == []
        assert reopened.verify_chain(TRADE_ID).ok is True
    finally:
        reopened.close()


def test_explicit_rollback_leaves_no_half_written_event(tmp_path: Path) -> None:
    path = tmp_path / "rollback.db"
    SqliteStore(path).close()  # create the schema

    event = TradeEvent(
        event_id="evt_crash",
        trade_id=TRADE_ID,
        seq=1,
        event_type="TradeProposed",
        actor=proposed_payload().buyer,
        payload=proposed_payload(),
        created_at=NOW,
        command_id="cmd_crash",
        prev_hash="0" * 64,
    )

    conn = sqlite3.connect(str(path), isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO trades (trade_id, created_at, current_version) VALUES (?, ?, 0)",
            (TRADE_ID, "2026-12-07T12:00:00.000000Z"),
        )
        conn.execute(
            "INSERT INTO events "
            "(seq, trade_id, event_id, event_type, schema_version, prev_hash, hash, "
            " canonical_payload, created_at, command_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event.seq,
                event.trade_id,
                event.event_id,
                event.event_type,
                event.schema_version,
                event.prev_hash,
                event.hash,
                b"{}",
                "2026-12-07T12:00:00.000000Z",
                event.command_id,
            ),
        )
        conn.execute("ROLLBACK")
    finally:
        conn.close()

    # Nothing survived the rollback: neither the trade row nor the event row.
    conn = sqlite3.connect(str(path))
    try:
        counts = conn.execute(
            "SELECT (SELECT COUNT(*) FROM trades), (SELECT COUNT(*) FROM events)"
        ).fetchone()
    finally:
        conn.close()
    assert tuple(counts) == (0, 0)

    reopened = SqliteStore(path)
    try:
        assert reopened.load_events(TRADE_ID) == []
    finally:
        reopened.close()


def test_a_committed_batch_survives_reopening(tmp_path: Path) -> None:
    path = tmp_path / "committed.db"
    store, _, _ = open_store(path)
    append_all(store, happy_drafts())
    store.close()

    reopened = SqliteStore(path)
    try:
        assert len(reopened.load_events(TRADE_ID)) == 6
        assert reopened.verify_chain(TRADE_ID).ok is True
    finally:
        reopened.close()
