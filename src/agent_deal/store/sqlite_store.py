"""SQLite event store (standard library only).

What this layer guarantees
--------------------------
* **Append-only.** ``events`` is only ever ``INSERT``ed by this module; there is
  no update or delete path.
* **Per-trade sequencing.** ``seq`` is assigned inside ``BEGIN IMMEDIATE`` and
  additionally guarded by ``UNIQUE(trade_id, seq)``.
* **Idempotency.** One ``commands`` row per ``(trade_id, idempotency_key)``; a
  repeat with the same fingerprint returns the stored event and writes nothing.
* **Hash chain.** Every event's ``hash`` covers ``prev_hash`` and the canonical
  envelope; ``verify_chain`` recomputes it from raw rows and **never** calls
  ``TradeEvent.from_dict`` (decoding would trust the very payload it is
  supposed to check).
* **No hidden clock.** ``created_at`` comes from the injected :class:`Clock`;
  ``global_seq`` is assigned by SQLite's AUTOINCREMENT and is *not* part of the
  hash.

What this layer deliberately does **not** do: enforce the payment/state machine.
An event is a fact produced by a command; ``machine.replay`` is what decides
whether the sequence of facts is legal.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from typing import Any

from agent_deal.canonical import canonical_json, from_canonical_json
from agent_deal.clock import Clock, SystemClock
from agent_deal.errors import (
    CanonicalizationError,
    ConcurrencyError,
    HashingError,
    IdempotencyConflict,
    StoreError,
    StoreSchemaError,
)
from agent_deal.events.envelope import EventDraft, TradeEvent
from agent_deal.hashing import GENESIS_PREV_HASH, event_hash, sha256_hex
from agent_deal.ids import EventIdGenerator, Uuid7EventIdGenerator
from agent_deal.machine.replay import replay as replay_events
from agent_deal.models.state import TradeView, format_event_time, parse_event_time
from agent_deal.store.protocol import (
    AppendRequest,
    ChainVerification,
    CommandRecord,
)

__all__ = ["SqliteStore", "fingerprint_of_draft"]

_MEMORY = ":memory:"
_MAX_KEY_LENGTH = 128

_MIGRATION_RE = re.compile(r"\A(\d{4})_.*\.sql\Z")


def _discover_migrations() -> list[tuple[int, str]]:
    """Read ``migrations/NNNN_*.sql``, sorted by version number.

    Raises:
        StoreSchemaError: a file name does not match ``NNNN_*.sql``.
    """
    base = files("agent_deal.store").joinpath("migrations")
    found: list[tuple[int, str]] = []
    for entry in sorted(base.iterdir(), key=lambda item: item.name):
        name = entry.name
        if not name.endswith(".sql"):
            continue
        match = _MIGRATION_RE.match(name)
        if match is None:
            raise StoreSchemaError(f"migration filename must match NNNN_*.sql: {name!r}")
        found.append((int(match.group(1)), entry.read_text(encoding="utf-8")))
    return found


def _validate_migration_versions(migrations: list[tuple[int, str]]) -> None:
    versions = [version for version, _ in migrations]
    if versions != list(range(1, len(versions) + 1)):
        raise StoreSchemaError(f"migration versions must be contiguous 1..N, got {versions}")


def _split_statements(text: str) -> list[str]:
    """Split a migration script into individual SQL statements.

    The migration files are DDL we author: no triggers and no string literals
    that contain a semicolon, so splitting on ``;`` is safe.  Full-line ``--``
    comments are stripped first.
    """
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("--")]
    body = "\n".join(lines)
    return [statement.strip() for statement in body.split(";") if statement.strip()]


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Bring ``user_version`` up to the newest migration, each inside its own
    ``BEGIN IMMEDIATE`` transaction.

    The current version is re-read *inside* the transaction so two processes
    racing to migrate the same file serialize correctly: the loser sees the
    winner's version and skips the already-applied migration.
    """
    migrations = _discover_migrations()
    _validate_migration_versions(migrations)
    for version, text in migrations:
        conn.execute("BEGIN IMMEDIATE")
        try:
            current = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version > current:
                for statement in _split_statements(text):
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {version}")
        except BaseException as exc:
            conn.execute("ROLLBACK")
            raise StoreSchemaError(f"migration {version:04d} failed: {exc}") from exc
        else:
            conn.execute("COMMIT")


def fingerprint_of_draft(draft: EventDraft) -> str:
    """Hash the part of a command that must not change between retries.

    Deliberately excludes ``created_at``, ``event_id``, ``seq`` and every hash:
    a retry is the *same intent* even if it is stamped, numbered and chained
    differently.
    """
    material = {
        "kind": draft.event_type,
        "trade_id": draft.trade_id,
        "actor": draft.actor.to_dict(),
        "payload": draft.payload.to_dict(),
    }
    return sha256_hex(canonical_json(material))


def _require_key(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError(f"idempotency_key must be str, got {type(value).__name__}")
    if not value.strip():
        raise ValueError("idempotency_key must not be empty")
    if len(value) > _MAX_KEY_LENGTH:
        raise ValueError(f"idempotency_key must be at most {_MAX_KEY_LENGTH} characters")
    return value


def _require_trade_id(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError(f"trade_id must be str, got {type(value).__name__}")
    if not value.strip():
        raise ValueError("trade_id must not be empty")
    return value


class SqliteStore:
    """One append-only event stream per trade, persisted in SQLite.

    Args:
        path: database file; ``":memory:"`` keeps everything in one connection.
        clock: source of ``created_at``.  The draft's own ``created_at`` is
            ignored -- the store stamps the event when it is appended, so a
            retried command cannot backdate itself.
        id_generator: source of ``event_id``.  The draft's own ``event_id``,
            ``seq``, ``prev_hash`` and ``hash`` are likewise ignored: the store
            assigns them.
    """

    def __init__(
        self,
        path: str | Path = _MEMORY,
        *,
        clock: Clock | None = None,
        id_generator: EventIdGenerator | None = None,
    ) -> None:
        self._path = str(path)
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._ids: EventIdGenerator = (
            id_generator if id_generator is not None else Uuid7EventIdGenerator()
        )
        self._in_transaction = False
        self._conn = self._connect()

    # -- connection --------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA synchronous = FULL")
        if self._path != _MEMORY:
            mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if str(mode).lower() != "wal":  # pragma: no cover - filesystem dependent
                raise StoreError(f"could not enable WAL on {self._path!r} (got {mode!r})")
        try:
            _apply_migrations(conn)
        except BaseException:
            conn.close()
            raise
        return conn

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> SqliteStore:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @property
    def path(self) -> str:
        return self._path

    # -- append ------------------------------------------------------------

    def append_event(
        self,
        draft: EventDraft,
        idempotency_key: str,
        expected_version: int | None = None,
    ) -> TradeEvent:
        return self.append_events([AppendRequest(draft, idempotency_key, expected_version)])[0]

    def append_events(self, requests: Sequence[AppendRequest]) -> list[TradeEvent]:
        batch = list(requests)
        if not batch:
            return []
        if self._in_transaction:
            raise StoreError("append_events is not re-entrant (a transaction is already open)")

        self._conn.execute("BEGIN IMMEDIATE")
        self._in_transaction = True
        try:
            results = [self._append_locked(request) for request in batch]
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")
        finally:
            self._in_transaction = False
        return results

    def _append_locked(self, request: AppendRequest) -> TradeEvent:
        draft = request.draft
        key = _require_key(request.idempotency_key)
        fingerprint = fingerprint_of_draft(draft)

        existing = self.read_command(draft.trade_id, key)
        if existing is not None:
            if existing.fingerprint != fingerprint:
                raise IdempotencyConflict(draft.trade_id, key)
            return self._load_event_by_id(existing.event_ids[-1])

        current_version = self._current_version(draft.trade_id)
        if request.expected_version is not None and request.expected_version != current_version:
            raise ConcurrencyError(request.expected_version, current_version)

        max_seq = self._max_seq(draft.trade_id)
        if max_seq != current_version:
            raise StoreError(
                f"trade {draft.trade_id} is inconsistent: "
                f"max(seq)={max_seq} but current_version={current_version}"
            )

        event = TradeEvent(
            event_id=self._ids.new_event_id(draft.trade_id),
            trade_id=draft.trade_id,
            seq=max_seq + 1,
            event_type=draft.event_type,
            actor=draft.actor,
            payload=draft.payload,
            created_at=self._clock.now(),
            command_id=draft.command_id,
            prev_hash=self._last_hash(draft.trade_id),
            schema_version=draft.schema_version,
            trace_id=draft.trace_id,
            span_id=draft.span_id,
            signer_did=draft.signer_did,
            actor_signature=draft.actor_signature,
        )
        global_seq = self._insert_event(event)

        self._conn.execute(
            "INSERT INTO commands "
            "(trade_id, idempotency_key, fingerprint, command_id, event_ids_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                draft.trade_id,
                key,
                fingerprint,
                event.command_id,
                json.dumps([event.event_id]),
                format_event_time(event.created_at),
            ),
        )
        return replace(event, global_seq=global_seq)

    def _insert_event(self, event: TradeEvent) -> int:
        row = self._conn.execute(
            "SELECT 1 FROM trades WHERE trade_id = ?", (event.trade_id,)
        ).fetchone()
        if row is None:
            self._conn.execute(
                "INSERT INTO trades (trade_id, created_at, current_version) VALUES (?, ?, 0)",
                (event.trade_id, format_event_time(event.created_at)),
            )

        cursor = self._conn.execute(
            "INSERT INTO events "
            "(seq, trade_id, event_id, event_type, schema_version, prev_hash, hash, "
            " canonical_payload, created_at, command_id, trace_id, span_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event.seq,
                event.trade_id,
                event.event_id,
                event.event_type,
                event.schema_version,
                event.prev_hash,
                event.hash,
                canonical_json(event.hashable_envelope()),
                format_event_time(event.created_at),
                event.command_id,
                event.trace_id,
                event.span_id,
            ),
        )
        self._conn.execute(
            "UPDATE trades SET current_version = ? WHERE trade_id = ?",
            (event.seq, event.trade_id),
        )
        return int(cursor.lastrowid or 0)

    # -- read --------------------------------------------------------------

    def _current_version(self, trade_id: str) -> int:
        row = self._conn.execute(
            "SELECT current_version FROM trades WHERE trade_id = ?", (trade_id,)
        ).fetchone()
        return 0 if row is None else int(row["current_version"])

    def _max_seq(self, trade_id: str) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM events WHERE trade_id = ?", (trade_id,)
        ).fetchone()
        return int(row[0])

    def _last_hash(self, trade_id: str) -> str:
        row = self._conn.execute(
            "SELECT hash FROM events WHERE trade_id = ? ORDER BY seq DESC LIMIT 1",
            (trade_id,),
        ).fetchone()
        return GENESIS_PREV_HASH if row is None else str(row["hash"])

    def load_events(self, trade_id: str, until_seq: int | None = None) -> list[TradeEvent]:
        _require_trade_id(trade_id)
        sql = (
            "SELECT canonical_payload, hash, global_seq, trace_id, span_id FROM events "
            "WHERE trade_id = ?"
        )
        params: list[Any] = [trade_id]
        if until_seq is not None:
            if isinstance(until_seq, bool) or not isinstance(until_seq, int) or until_seq < 1:
                raise ValueError("until_seq must be a positive int")
            sql += " AND seq <= ?"
            params.append(until_seq)
        sql += " ORDER BY seq"
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_event(row) for row in rows]

    def _row_to_event(self, row: sqlite3.Row) -> TradeEvent:
        data = from_canonical_json(row["canonical_payload"])
        # `hash` and `global_seq` live in columns, not in the hashed envelope.
        data["hash"] = str(row["hash"])
        data["global_seq"] = row["global_seq"]
        data["trace_id"] = str(row["trace_id"])
        data["span_id"] = str(row["span_id"])
        return TradeEvent.from_dict(data)

    def _load_event_by_id(self, event_id: str) -> TradeEvent:
        sql = (
            "SELECT canonical_payload, hash, global_seq, trace_id, span_id "
            "FROM events WHERE event_id = ?"
        )
        row = self._conn.execute(sql, (event_id,)).fetchone()
        if row is None:
            raise StoreError(f"command log references a missing event: {event_id}")
        return self._row_to_event(row)

    def _command_from_row(self, trade_id: str, row: sqlite3.Row) -> CommandRecord:
        return CommandRecord(
            command_id=str(row["command_id"]),
            trade_id=trade_id,
            idempotency_key=str(row["idempotency_key"]),
            fingerprint=str(row["fingerprint"]),
            event_ids=tuple(str(item) for item in json.loads(row["event_ids_json"])),
            created_at=parse_event_time(row["created_at"]),
        )

    def read_command(self, trade_id: str, idempotency_key: str) -> CommandRecord | None:
        row = self._conn.execute(
            "SELECT idempotency_key, command_id, fingerprint, event_ids_json, created_at "
            "FROM commands WHERE trade_id = ? AND idempotency_key = ?",
            (trade_id, idempotency_key),
        ).fetchone()
        if row is None:
            return None
        return self._command_from_row(trade_id, row)

    def list_commands(self, trade_id: str) -> list[CommandRecord]:
        rows = self._conn.execute(
            "SELECT idempotency_key, command_id, fingerprint, event_ids_json, created_at "
            "FROM commands WHERE trade_id = ? ORDER BY rowid",
            (trade_id,),
        ).fetchall()
        return [self._command_from_row(trade_id, row) for row in rows]

    def record_evidence(
        self,
        *,
        sha256: str,
        kind: str,
        size_bytes: int,
        media_type: str | None,
        created_at: datetime,
    ) -> None:
        """Record one blob's metadata in ``evidence_index`` (dedupe by digest).

        This is the write-side of the :class:`~agent_deal.evidence.EvidenceIndex`
        protocol; a repeated digest is ignored rather than duplicating the row.
        """
        self._conn.execute(
            "INSERT OR IGNORE INTO evidence_index "
            "(sha256, kind, size_bytes, media_type, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (sha256, kind, size_bytes, media_type, format_event_time(created_at)),
        )

    # -- verification ------------------------------------------------------

    def verify_chain(self, trade_id: str) -> ChainVerification:
        """Recompute the chain from raw rows.

        This path must not call ``TradeEvent.from_dict`` or any payload class:
        it only needs ``prev_hash``, ``hash`` and the canonical envelope, and
        decoding the payload first would mean trusting the data being checked.
        """
        _require_trade_id(trade_id)
        rows = self._conn.execute(
            "SELECT seq, prev_hash, hash, canonical_payload FROM events "
            "WHERE trade_id = ? ORDER BY seq",
            (trade_id,),
        ).fetchall()

        expected_seq = 1
        expected_prev = GENESIS_PREV_HASH
        for row in rows:
            seq = int(row["seq"])
            if seq != expected_seq:
                return ChainVerification(ok=False, broken_at_seq=seq, reason="seq_gap")
            if str(row["prev_hash"]) != expected_prev:
                return ChainVerification(ok=False, broken_at_seq=seq, reason="prev_hash_mismatch")
            try:
                recomputed = event_hash(from_canonical_json(row["canonical_payload"]))
            except (CanonicalizationError, HashingError):
                return ChainVerification(ok=False, broken_at_seq=seq, reason="payload_undecodable")
            if recomputed != str(row["hash"]):
                return ChainVerification(ok=False, broken_at_seq=seq, reason="hash_mismatch")
            expected_seq += 1
            expected_prev = str(row["hash"])

        return ChainVerification(ok=True)

    # -- replay ------------------------------------------------------------

    def replay(self, trade_id: str, until_seq: int | None = None) -> TradeView:
        return replay_events(self.load_events(trade_id, until_seq=until_seq))

    def list_trades(self) -> list[str]:
        rows = self._conn.execute("SELECT trade_id FROM trades ORDER BY rowid").fetchall()
        return [str(row["trade_id"]) for row in rows]

    def schema_version(self) -> int:
        return int(self._conn.execute("PRAGMA user_version").fetchone()[0])
