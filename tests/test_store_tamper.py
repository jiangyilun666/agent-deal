"""T-TAMPER: direct SQL tampering must be visible to ``verify_chain``."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from agent_deal.canonical import canonical_json, from_canonical_json
from agent_deal.events import TradeEvent
from agent_deal.hashing import GENESIS_PREV_HASH
from agent_deal.store import SqliteStore
from tests.factories import NOW, TRADE_ID, evidence_payload, make_event
from tests.store_helpers import append_all, happy_drafts, open_store

FAKE_HASH = "f" * 64


@pytest.fixture()
def seeded(tmp_path: Path) -> Path:
    path = tmp_path / "tamper.db"
    store, _, _ = open_store(path)
    append_all(store, happy_drafts()[:4])
    store.close()
    return path


def _execute(path: Path, sql: str, params: tuple[object, ...] = ()) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def _verify(path: Path):
    store = SqliteStore(path)
    try:
        return store.verify_chain(TRADE_ID)
    finally:
        store.close()


# --- T-TAMPER-01: hash column rewritten -----------------------------------


def test_rewritten_hash_is_detected(seeded: Path) -> None:
    _execute(seeded, "UPDATE events SET hash = ? WHERE seq = 2", (FAKE_HASH,))
    result = _verify(seeded)
    assert result.ok is False
    assert result.broken_at_seq == 2
    assert result.reason == "hash_mismatch"


# --- T-TAMPER-02: payload rewritten ---------------------------------------


def test_rewritten_payload_is_detected(seeded: Path) -> None:
    conn = sqlite3.connect(str(seeded))
    try:
        blob = conn.execute(
            "SELECT canonical_payload FROM events WHERE seq = 3"
        ).fetchone()[0]
    finally:
        conn.close()

    envelope = from_canonical_json(blob)
    envelope["created_at"] = "2020-01-01T00:00:00.000000Z"
    _execute(
        seeded,
        "UPDATE events SET canonical_payload = ? WHERE seq = 3",
        (canonical_json(envelope),),
    )

    result = _verify(seeded)
    assert result.ok is False
    assert result.broken_at_seq == 3
    assert result.reason == "hash_mismatch"


def test_undecodable_payload_is_reported(seeded: Path) -> None:
    _execute(
        seeded,
        "UPDATE events SET canonical_payload = ? WHERE seq = 2",
        (b"not json at all",),
    )
    result = _verify(seeded)
    assert result.ok is False
    assert result.broken_at_seq == 2
    assert result.reason == "payload_undecodable"


# --- T-TAMPER-03: an event deleted ---------------------------------------


def test_deleted_event_shows_up_as_a_sequence_gap(seeded: Path) -> None:
    _execute(seeded, "DELETE FROM events WHERE seq = 2")
    result = _verify(seeded)
    assert result.ok is False
    assert result.broken_at_seq == 3
    assert result.reason == "seq_gap"


# --- T-TAMPER-04: a forged event -----------------------------------------


def test_forged_event_with_a_wrong_prev_hash_is_detected(seeded: Path) -> None:
    forged = make_event(
        seq=5,
        payload=evidence_payload(evidence_id="evd_forged"),
        prev_hash=GENESIS_PREV_HASH,  # not the hash of event 4
        created_at=NOW,
    )
    _execute(
        seeded,
        "INSERT INTO events "
        "(seq, trade_id, event_id, event_type, schema_version, prev_hash, hash, "
        " canonical_payload, created_at, command_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            5,
            TRADE_ID,
            "evt_forged",
            forged.event_type,
            forged.schema_version,
            forged.prev_hash,
            forged.hash,
            canonical_json(forged.hashable_envelope()),
            "2026-12-07T12:00:00.000000Z",
            forged.command_id,
        ),
    )

    result = _verify(seeded)
    assert result.ok is False
    assert result.broken_at_seq == 5
    assert result.reason == "prev_hash_mismatch"


# --- the verification path must not trust the payload decoder -------------


def test_verify_chain_never_calls_the_payload_decoder(
    seeded: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(cls: object, data: object) -> TradeEvent:
        raise AssertionError("verify_chain must not decode payloads")

    monkeypatch.setattr(TradeEvent, "from_dict", classmethod(explode))

    store = SqliteStore(seeded)
    try:
        assert store.verify_chain(TRADE_ID).ok is True
    finally:
        store.close()
