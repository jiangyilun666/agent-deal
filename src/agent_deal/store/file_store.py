"""File-backed ``AbstractTradeStore``: one JSONL event log per trade.

Layout::

    <root>/<trade_id>/events.jsonl     # one persisted event per line
    <root>/<trade_id>/commands.jsonl   # idempotency log: key -> fingerprint
    <root>/<trade_id>/.lock            # cross-process write mutex

Appends are serialized by a lock file created with ``O_CREAT|O_EXCL``, so two
**processes** cannot interleave a write; inside one process the async kernel's
``asyncio.Lock`` serializes coroutines.  Optimistic concurrency is enforced by
``expected_version`` against the current line count.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Sequence
from pathlib import Path

from agent_deal.clock import Clock, SystemClock
from agent_deal.errors import ConcurrencyError, IdempotencyConflict, StoreError
from agent_deal.events.envelope import TradeEvent
from agent_deal.hashing import GENESIS_PREV_HASH, event_hash
from agent_deal.ids import EventIdGenerator, Uuid7EventIdGenerator
from agent_deal.machine.replay import replay as replay_events
from agent_deal.models.state import TradeView
from agent_deal.store.protocol import AppendRequest, ChainVerification, CommandRecord
from agent_deal.store.sqlite_store import fingerprint_of_draft

__all__ = ["FileStore"]

_LOCK_TIMEOUT_SECONDS = 5.0
_LOCK_SLEEP_SECONDS = 0.002


class FileStore:
    """A dependency-free, cross-process-safe append-only store."""

    def __init__(
        self,
        root: str | Path,
        *,
        clock: Clock | None = None,
        id_generator: EventIdGenerator | None = None,
    ) -> None:
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._ids: EventIdGenerator = (
            id_generator if id_generator is not None else Uuid7EventIdGenerator()
        )

    # -- paths ------------------------------------------------------------

    def _trade_dir(self, trade_id: str) -> Path:
        safe = trade_id.replace("/", "_").replace("\\", "_")
        if not safe or safe in (".", ".."):
            raise StoreError(f"invalid trade id {trade_id!r}")
        return self._root / safe

    def _events_path(self, trade_id: str) -> Path:
        return self._trade_dir(trade_id) / "events.jsonl"

    def _commands_path(self, trade_id: str) -> Path:
        return self._trade_dir(trade_id) / "commands.jsonl"

    def _lock_path(self, trade_id: str) -> Path:
        return self._trade_dir(trade_id) / ".lock"

    # -- cross-process mutex ---------------------------------------------

    def _acquire(self, trade_id: str) -> Path:
        self._trade_dir(trade_id).mkdir(parents=True, exist_ok=True)
        lock = self._lock_path(trade_id)
        deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
        while True:
            try:
                fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                return lock
            except FileExistsError:
                if time.monotonic() > deadline:
                    raise StoreError(f"timed out acquiring the write lock for {trade_id}") from None
                time.sleep(_LOCK_SLEEP_SECONDS)

    def _release(self, lock: Path) -> None:
        try:
            lock.unlink()
        except FileNotFoundError:  # pragma: no cover - already gone
            pass

    # -- reading ----------------------------------------------------------

    def _read_jsonl(self, path: Path) -> list[dict]:
        if not path.exists():
            return []
        rows: list[dict] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    def load_events(self, trade_id: str, until_seq: int | None = None) -> list[TradeEvent]:
        rows = self._read_jsonl(self._events_path(trade_id))
        events = [TradeEvent.from_dict(row) for row in rows]
        if until_seq is not None:
            events = [event for event in events if event.seq <= until_seq]
        return events

    def replay(self, trade_id: str, until_seq: int | None = None) -> TradeView:
        return replay_events(self.load_events(trade_id, until_seq=until_seq))

    def list_trades(self) -> list[str]:
        return sorted(
            child.name
            for child in self._root.iterdir()
            if child.is_dir() and (child / "events.jsonl").exists()
        )

    def read_command(self, trade_id: str, idempotency_key: str) -> CommandRecord | None:
        for row in self._read_jsonl(self._commands_path(trade_id)):
            if row["idempotency_key"] == idempotency_key:
                return CommandRecord(
                    trade_id=trade_id,
                    idempotency_key=idempotency_key,
                    fingerprint=row["fingerprint"],
                    command_id=row["command_id"],
                    event_ids=tuple(row["event_ids"]),
                    created_at=self._clock.now(),
                )
        return None

    def verify_chain(self, trade_id: str) -> ChainVerification:
        expected_prev = GENESIS_PREV_HASH
        for index, row in enumerate(self._read_jsonl(self._events_path(trade_id)), start=1):
            if int(row["seq"]) != index:
                return ChainVerification(ok=False, broken_at_seq=index, reason="seq_gap")
            if str(row["prev_hash"]) != expected_prev:
                return ChainVerification(ok=False, broken_at_seq=index, reason="prev_hash_mismatch")
            try:
                event = TradeEvent.from_dict(row)
            except Exception as exc:  # noqa: BLE001 - any decode failure is tampering
                return ChainVerification(ok=False, broken_at_seq=index, reason=str(exc))
            if event_hash(event.hashable_envelope()) != str(row["hash"]):
                return ChainVerification(ok=False, broken_at_seq=index, reason="hash_mismatch")
            expected_prev = str(row["hash"])
        return ChainVerification(ok=True, broken_at_seq=None, reason="")

    # -- writing ----------------------------------------------------------

    def append_event(
        self,
        draft,
        idempotency_key: str,
        expected_version: int | None = None,
    ) -> TradeEvent:
        return self.append_events([AppendRequest(draft, idempotency_key, expected_version)])[0]

    def append_events(self, requests: Sequence[AppendRequest]) -> list[TradeEvent]:
        if not requests:
            return []
        trade_id = requests[0].draft.trade_id
        lock = self._acquire(trade_id)
        try:
            commands = self._read_jsonl(self._commands_path(trade_id))
            events = self.load_events(trade_id)
            by_key = {row["idempotency_key"]: row for row in commands}
            results: list[TradeEvent] = []
            for request in requests:
                fingerprint = fingerprint_of_draft(request.draft)
                existing = by_key.get(request.idempotency_key)
                if existing is not None:
                    if existing["fingerprint"] != fingerprint:
                        raise IdempotencyConflict(trade_id, request.idempotency_key)
                    wanted = existing["event_ids"][-1]
                    results.append(next(event for event in events if event.event_id == wanted))
                    continue
                current = len(events)
                if request.expected_version is not None and request.expected_version != current:
                    raise ConcurrencyError(request.expected_version, current)
                event = TradeEvent(
                    event_id=self._ids.new_event_id(trade_id),
                    trade_id=trade_id,
                    seq=current + 1,
                    event_type=request.draft.event_type,
                    actor=request.draft.actor,
                    payload=request.draft.payload,
                    created_at=self._clock.now(),
                    command_id=request.draft.command_id,
                    prev_hash=events[-1].hash if events else GENESIS_PREV_HASH,
                    schema_version=request.draft.schema_version,
                    trace_id=request.draft.trace_id,
                    span_id=request.draft.span_id,
                )
                self._append_line(self._events_path(trade_id), event.to_dict())
                self._append_line(
                    self._commands_path(trade_id),
                    {
                        "idempotency_key": request.idempotency_key,
                        "fingerprint": fingerprint,
                        "command_id": event.command_id,
                        "event_ids": [event.event_id],
                    },
                )
                events.append(event)
                by_key[request.idempotency_key] = {
                    "idempotency_key": request.idempotency_key,
                    "fingerprint": fingerprint,
                    "command_id": event.command_id,
                    "event_ids": [event.event_id],
                }
                results.append(event)
            return results
        finally:
            self._release(lock)

    def _append_line(self, path: Path, data: dict) -> None:
        line = json.dumps(data, sort_keys=True, ensure_ascii=False) + "\n"
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())

    def close(self) -> None:
        """No persistent handle: kept for interface parity with SqliteStore."""
