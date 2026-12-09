"""T-MIG: versioned schema migrations (0001 -> 0002)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from agent_deal import StoreSchemaError
from agent_deal.store import SqliteStore
from agent_deal.store import sqlite_store as sqlite_store_module
from tests.factories import TRADE_ID


def _user_version(path: Path) -> int:
    conn = sqlite3.connect(str(path))
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def _tables(path: Path) -> set[str]:
    conn = sqlite3.connect(str(path))
    try:
        return {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        conn.close()


# --- T-MIG-01 -------------------------------------------------------------


def test_empty_database_migrates_to_the_latest_version(tmp_path: Path) -> None:
    path = tmp_path / "fresh.db"
    SqliteStore(path).close()
    assert _user_version(path) == 4
    assert {"trades", "events", "commands", "evidence_index"} <= _tables(path)
    # 0003 added the media_type column to evidence_index
    conn = sqlite3.connect(str(path))
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(evidence_index)")]
    finally:
        conn.close()
    assert "media_type" in columns


# --- T-MIG-02 -------------------------------------------------------------


def test_a_version_one_database_gains_the_index_without_losing_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "v1.db"
    real = sqlite_store_module._discover_migrations()

    # Simulate an old database that only ever saw migration 0001.
    monkeypatch.setattr(
        sqlite_store_module, "_discover_migrations", lambda: [(1, real[0][1])]
    )
    store = SqliteStore(path)
    store.close()
    monkeypatch.undo()

    # A v1-era row: the trace columns do not exist yet, and the envelope has no
    # trace fields. Its hash was computed over the business subset only.
    from agent_deal.canonical import canonical_json
    from agent_deal.hashing import GENESIS_PREV_HASH, event_hash
    from tests.factories import BUYER, proposed_payload

    v1 = {
        "event_id": "evt_old",
        "trade_id": TRADE_ID,
        "seq": 1,
        "event_type": "TradeProposed",
        "actor": BUYER.to_dict(),
        "payload": proposed_payload().to_dict(),
        "created_at": "2024-01-01T00:00:00.000000Z",
        "command_id": "k1",
        "prev_hash": GENESIS_PREV_HASH,
        "schema_version": 1,
    }
    conn = sqlite3.connect(str(path))
    conn.execute(
        "INSERT INTO trades (trade_id, created_at, current_version) VALUES (?, ?, 1)",
        (TRADE_ID, "2024-01-01T00:00:00.000000Z"),
    )
    conn.execute(
        "INSERT INTO events (seq, trade_id, event_id, event_type, schema_version, "
        "prev_hash, hash, canonical_payload, created_at, command_id) "
        "VALUES (1, ?, 'evt_old', 'TradeProposed', 1, ?, ?, ?, ?, 'k1')",
        (TRADE_ID, GENESIS_PREV_HASH, event_hash(v1), canonical_json(v1),
         "2024-01-01T00:00:00.000000Z"),
    )
    conn.commit()
    conn.close()

    assert _user_version(path) == 1

    reopened = SqliteStore(path)
    try:
        assert _user_version(path) == 4
        assert "evidence_index" in _tables(path)
        events = reopened.load_events(TRADE_ID)
        assert len(events) == 1  # old data survives
        assert events[0].schema_version == 1
        assert events[0].trace_id == ""
    finally:
        reopened.close()


# --- T-MIG-03 -------------------------------------------------------------


def test_a_failed_migration_rolls_back_and_keeps_user_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "broken.db"
    real = sqlite_store_module._discover_migrations()
    broken_0002 = "CREATE TABLE should_not_exist (x INTEGER);\nSELECT * FROM no_such_table;\n"
    monkeypatch.setattr(
        sqlite_store_module,
        "_discover_migrations",
        lambda: [(1, real[0][1]), (2, broken_0002)],
    )

    with pytest.raises(StoreSchemaError, match="0002"):
        SqliteStore(path)

    assert _user_version(path) == 1  # 0001 applied, 0002 rolled back
    tables = _tables(path)
    assert "events" in tables  # 0001 survived
    assert "should_not_exist" not in tables  # partial 0002 rolled back


def test_missing_or_gapped_migrations_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sqlite_store_module,
        "_discover_migrations",
        lambda: [(1, "CREATE TABLE a (x INTEGER);"), (3, "CREATE TABLE b (x INTEGER);")],
    )
    with pytest.raises(StoreSchemaError, match="contiguous"):
        sqlite_store_module._validate_migration_versions(
            sqlite_store_module._discover_migrations()
        )


# --- T-MIG-04 -------------------------------------------------------------


def test_migrations_are_discoverable_at_runtime() -> None:
    migrations = sqlite_store_module._discover_migrations()
    assert [version for version, _ in migrations] == [1, 2, 3, 4]
    assert all(text.strip() for _, text in migrations)
    assert "evidence_index" in migrations[1][1]
    assert "media_type" in migrations[2][1]


# --- discovery edge cases ------------------------------------------------


class _FakeEntry:
    def __init__(self, name: str) -> None:
        self.name = name

    def read_text(self, encoding: str | None = None) -> str:
        return "CREATE TABLE x (y INTEGER);"


class _FakeDir:
    def __init__(self, entries: list[str]) -> None:
        self._entries = entries

    def iterdir(self) -> object:
        return iter([_FakeEntry(name) for name in self._entries])


class _FakeBase:
    def __init__(self, entries: list[str]) -> None:
        self._entries = entries

    def joinpath(self, sub: str) -> _FakeDir:
        return _FakeDir(self._entries)


def test_non_sql_files_are_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sqlite_store_module, "files", lambda package: _FakeBase(["0001_init.sql", ".DS_Store"])
    )
    migrations = sqlite_store_module._discover_migrations()
    assert [version for version, _ in migrations] == [1]


def test_badly_named_migration_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sqlite_store_module,
        "files",
        lambda package: _FakeBase(["0001_init.sql", "not_a_number.sql"]),
    )
    with pytest.raises(StoreSchemaError, match="NNNN"):
        sqlite_store_module._discover_migrations()
