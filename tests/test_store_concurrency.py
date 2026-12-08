"""T-CONC: two real OS processes appending to the same database file.

Results travel through small JSON files rather than a ``Queue``: the sandbox this
project is developed in denies named-pipe creation (``WinError 5``), and a file
is both simpler to debug and independent of the IPC mechanism.  Concurrency is
forced by the ``expected_version`` both children pass, not by timing.
"""

from __future__ import annotations

import json
import multiprocessing
from pathlib import Path
from typing import Any

from agent_deal.clock import FakeClock
from agent_deal.errors import ConcurrencyError, IdempotencyConflict
from agent_deal.events import EventDraft
from agent_deal.ids import Uuid7EventIdGenerator
from agent_deal.store import SqliteStore
from tests.factories import NOW, TRADE_ID, funded_payload, make_draft, proposed_payload
from tests.store_helpers import open_store

_TIMEOUT = 90.0


def _worker_draft(trade_id: str) -> EventDraft:
    return make_draft(seq=2, payload=funded_payload(), trade_id=trade_id)


def _race_worker(
    db_path: str,
    trade_id: str,
    idempotency_key: str,
    expected_version: int | None,
    out_path: str,
) -> None:
    result: dict[str, Any]
    try:
        store = SqliteStore(
            db_path,
            clock=FakeClock(NOW),
            id_generator=Uuid7EventIdGenerator(),
        )
        try:
            event = store.append_event(
                _worker_draft(trade_id),
                idempotency_key,
                expected_version=expected_version,
            )
        finally:
            store.close()
        result = {"status": "ok", "event_id": event.event_id, "seq": event.seq}
    except ConcurrencyError as exc:
        result = {"status": "concurrency", "message": str(exc), "seq": -1}
    except IdempotencyConflict as exc:
        result = {"status": "idempotency", "message": str(exc), "seq": -1}
    except BaseException as exc:
        result = {"status": "error", "message": repr(exc), "seq": -1}

    Path(out_path).write_text(json.dumps(result), encoding="utf-8")


def _run_race(
    db_path: str,
    keys: list[str],
    expected_version: int | None,
    tmp_path: Path,
) -> list[dict[str, Any]]:
    context = multiprocessing.get_context("spawn")
    outputs = [tmp_path / f"worker_{index}.json" for index in range(len(keys))]
    processes = [
        context.Process(
            target=_race_worker,
            args=(db_path, TRADE_ID, key, expected_version, str(out)),
            daemon=True,
        )
        for key, out in zip(keys, outputs, strict=True)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=_TIMEOUT)
    for process in processes:
        assert process.exitcode == 0, f"worker exited with {process.exitcode}"

    return [json.loads(out.read_text(encoding="utf-8")) for out in outputs]


def _seed(path: Path) -> None:
    store, _, _ = open_store(path)
    store.append_event(make_draft(seq=1, payload=proposed_payload()), "seed")
    store.close()


# --- T-CONC-01: optimistic version guard ---------------------------------


def test_two_processes_racing_for_the_next_version(tmp_path: Path) -> None:
    db = str(tmp_path / "race.db")
    _seed(tmp_path / "race.db")

    results = _run_race(db, ["a", "b"], 1, tmp_path)
    kinds = sorted(result["status"] for result in results)
    assert kinds == ["concurrency", "ok"], results

    store, _, _ = open_store(db)
    try:
        events = store.load_events(TRADE_ID)
        assert [event.seq for event in events] == [1, 2]
        assert len(store.list_commands(TRADE_ID)) == 2
    finally:
        store.close()


def test_concurrency_error_reports_the_observed_version(tmp_path: Path) -> None:
    db = str(tmp_path / "race-version.db")
    _seed(tmp_path / "race-version.db")

    results = _run_race(db, ["a", "b"], 1, tmp_path)
    loser = next(result for result in results if result["status"] == "concurrency")
    assert "expected version 1" in loser["message"]
    assert "version 2" in loser["message"]


# --- T-CONC-02: same idempotency key from two processes -------------------


def test_two_processes_using_the_same_idempotency_key(tmp_path: Path) -> None:
    db = str(tmp_path / "same-key.db")
    _seed(tmp_path / "same-key.db")

    results = _run_race(db, ["same", "same"], None, tmp_path)
    assert [result["status"] for result in results] == ["ok", "ok"], results
    assert results[0]["event_id"] == results[1]["event_id"]  # one event, returned twice

    store, _, _ = open_store(db)
    try:
        events = store.load_events(TRADE_ID)
        assert len(events) == 2  # the seed plus exactly one funded event
        assert len(store.list_commands(TRADE_ID)) == 2
        assert len({event.event_id for event in events}) == 2
    finally:
        store.close()
