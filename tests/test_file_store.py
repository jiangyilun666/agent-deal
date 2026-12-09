"""T-FILESTORE: the file-backed store, OCC and cross-instance safety."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_deal import ConcurrencyError, IdempotencyConflict, StoreError, TradeStatus
from agent_deal.clock import FakeClock
from agent_deal.ids import DeterministicIdGenerator
from agent_deal.store.file_store import FileStore
from tests.cli_helpers import CLI_NOW
from tests.factories import TRADE_ID
from tests.store_helpers import happy_drafts


def _store(tmp_path: Path) -> FileStore:
    return FileStore(
        tmp_path / "data",
        clock=FakeClock(CLI_NOW),
        id_generator=DeterministicIdGenerator(),
    )


def test_append_and_replay(tmp_path: Path) -> None:
    store = _store(tmp_path)
    drafts = happy_drafts()
    store.append_event(drafts[0], "k1")
    events = store.load_events(TRADE_ID)
    assert len(events) == 1
    assert events[0].seq == 1
    assert events[0].prev_hash.startswith("0" * 8)
    assert store.replay(TRADE_ID).status is TradeStatus.PROPOSED


def test_append_full_happy_path(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for draft in happy_drafts():
        store.append_event(draft, draft.command_id)
    view = store.replay(TRADE_ID)
    assert view.status is TradeStatus.SETTLED
    assert view.released_minor == 12000
    assert store.verify_chain(TRADE_ID).ok is True


def test_occ_rejects_stale_version(tmp_path: Path) -> None:
    store = _store(tmp_path)
    drafts = happy_drafts()
    store.append_event(drafts[0], "k1", expected_version=0)
    with pytest.raises(ConcurrencyError):
        store.append_event(drafts[1], "k2", expected_version=0)


def test_occ_accepts_current_version(tmp_path: Path) -> None:
    store = _store(tmp_path)
    drafts = happy_drafts()
    store.append_event(drafts[0], "k1", expected_version=0)
    event = store.append_event(drafts[1], "k2", expected_version=1)
    assert event.seq == 2


def test_idempotent_repeat(tmp_path: Path) -> None:
    store = _store(tmp_path)
    draft = happy_drafts()[0]
    first = store.append_event(draft, "k1")
    second = store.append_event(draft, "k1")
    assert first.event_id == second.event_id
    assert len(store.load_events(TRADE_ID)) == 1


def test_reused_key_with_different_command_conflicts(tmp_path: Path) -> None:
    store = _store(tmp_path)
    drafts = happy_drafts()
    store.append_event(drafts[0], "k1")
    with pytest.raises(IdempotencyConflict):
        store.append_event(drafts[1], "k1")


def test_two_instances_share_the_log(tmp_path: Path) -> None:
    first = _store(tmp_path)
    first.append_event(happy_drafts()[0], "k1")
    second = FileStore(tmp_path / "data", clock=FakeClock(CLI_NOW),
                      id_generator=DeterministicIdGenerator())
    assert len(second.load_events(TRADE_ID)) == 1
    event = second.append_event(happy_drafts()[1], "k2", expected_version=1)
    assert event.seq == 2


def test_list_trades(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert store.list_trades() == []
    store.append_event(happy_drafts()[0], "k1")
    assert store.list_trades() == [TRADE_ID]


def test_verify_chain_detects_tampering(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for draft in happy_drafts()[:2]:
        store.append_event(draft, draft.command_id)
    assert store.verify_chain(TRADE_ID).ok is True

    path = tmp_path / "data" / TRADE_ID / "events.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[0])
    row["hash"] = "0" * 64
    lines[0] = json.dumps(row, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = store.verify_chain(TRADE_ID)
    assert result.ok is False
    assert result.broken_at_seq == 1


def test_close_is_a_noop(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.close()
    store.close()


def test_invalid_trade_id_is_rejected(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(StoreError):
        store.load_events("..")
    with pytest.raises(StoreError):
        store.load_events("")


def test_empty_batch_is_a_noop(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert store.append_events([]) == []


def test_read_command(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.append_event(happy_drafts()[0], "k1")
    record = store.read_command(TRADE_ID, "k1")
    assert record is not None
    assert record.idempotency_key == "k1"
    assert store.read_command(TRADE_ID, "missing") is None


def test_until_seq_truncates(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for draft in happy_drafts()[:2]:
        store.append_event(draft, draft.command_id)
    assert len(store.load_events(TRADE_ID, until_seq=1)) == 1


def test_verify_chain_detects_seq_gap(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for draft in happy_drafts()[:2]:
        store.append_event(draft, draft.command_id)
    path = tmp_path / "data" / TRADE_ID / "events.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(lines[1:]) + "\n", encoding="utf-8")
    result = store.verify_chain(TRADE_ID)
    assert result.ok is False
