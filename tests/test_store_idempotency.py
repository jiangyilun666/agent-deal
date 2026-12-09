"""T-IDEM: idempotent appends, conflicts, isolation and fingerprints."""

from __future__ import annotations

from datetime import timedelta

import pytest

from agent_deal import IdempotencyConflict
from agent_deal.store import AppendRequest, fingerprint_of_draft
from tests.factories import SELLER, TRADE_ID, make_draft, proposed_payload
from tests.store_helpers import append_all, draft_at, happy_drafts, open_store

# --- T-IDEM-01: same key, same fingerprint --------------------------------


def test_repeat_with_same_fingerprint_is_a_noop() -> None:
    store, _, _ = open_store()
    draft = draft_at(0)

    first = store.append_event(draft, "k1")
    second = store.append_event(draft, "k1")

    assert second.event_id == first.event_id
    assert second.to_dict() == first.to_dict()
    assert len(store.load_events(TRADE_ID)) == 1
    assert len(store.list_commands(TRADE_ID)) == 1
    store.close()


def test_repeat_returns_the_stored_event_even_after_the_clock_moved() -> None:
    store, clock, _ = open_store()
    draft = draft_at(0)
    first = store.append_event(draft, "k1")

    clock.advance(timedelta(hours=3))
    second = store.append_event(draft, "k1")

    assert second.created_at == first.created_at
    assert len(store.load_events(TRADE_ID)) == 1
    store.close()


# --- T-IDEM-02: same key, different fingerprint ---------------------------


def test_reused_key_with_a_different_command_conflicts_and_changes_nothing() -> None:
    store, _, _ = open_store()
    first = store.append_event(happy_drafts()[0], "k1")
    before = [event.to_dict() for event in store.load_events(TRADE_ID)]
    commands_before = store.list_commands(TRADE_ID)

    with pytest.raises(IdempotencyConflict) as excinfo:
        store.append_event(happy_drafts()[2], "k1")
    assert excinfo.value.trade_id == TRADE_ID
    assert excinfo.value.idempotency_key == "k1"

    assert [event.to_dict() for event in store.load_events(TRADE_ID)] == before
    assert store.list_commands(TRADE_ID) == commands_before
    record = store.read_command(TRADE_ID, "k1")
    assert record is not None
    assert record.event_ids == (first.event_id,)
    store.close()


def test_a_different_actor_is_a_different_command() -> None:
    store, _, _ = open_store()
    first = store.append_event(draft_at(0), "k1")
    other_actor = make_draft(seq=1, payload=proposed_payload(), actor=SELLER)
    with pytest.raises(IdempotencyConflict):
        store.append_event(other_actor, "k1")
    assert len(store.load_events(TRADE_ID)) == 1
    assert store.read_command(TRADE_ID, "k1").event_ids == (first.event_id,)  # type: ignore[union-attr]
    store.close()


# --- T-IDEM-03: key scope is per trade ------------------------------------


def test_the_same_key_on_two_trades_does_not_interfere() -> None:
    store, _, _ = open_store()
    left = make_draft(seq=1, payload=proposed_payload(), trade_id="trd_left")
    right = make_draft(seq=1, payload=proposed_payload(), trade_id="trd_right")

    left_event = store.append_event(left, "shared")
    right_event = store.append_event(right, "shared")

    assert left_event.event_id != right_event.event_id
    assert len(store.load_events("trd_left")) == 1
    assert len(store.load_events("trd_right")) == 1
    assert len(store.list_commands("trd_left")) == 1
    assert len(store.list_commands("trd_right")) == 1
    store.close()


# --- T-IDEM-04: duplicate key inside one batch ----------------------------


def test_duplicate_key_inside_a_batch_is_applied_once() -> None:
    store, _, _ = open_store()
    request = AppendRequest(draft=draft_at(0), idempotency_key="k1")

    events = store.append_events([request, request])

    assert len(events) == 2
    assert events[0].event_id == events[1].event_id
    assert len(store.load_events(TRADE_ID)) == 1
    assert len(store.list_commands(TRADE_ID)) == 1
    store.close()


def test_duplicate_key_inside_a_batch_with_a_different_body_conflicts() -> None:
    store, _, _ = open_store()
    with pytest.raises(IdempotencyConflict):
        store.append_events(
            [
                AppendRequest(draft_at(0), "k1"),
                AppendRequest(happy_drafts()[2], "k1"),
            ]
        )
    assert store.load_events(TRADE_ID) == []
    store.close()


# --- T-IDEM-05: fingerprint composition ----------------------------------


def test_fingerprint_ignores_created_at_and_event_id() -> None:
    early = draft_at(0)
    late = draft_at(3600, seq=9)  # different created_at and different event_id
    assert fingerprint_of_draft(early) == fingerprint_of_draft(late)

    store, _, _ = open_store()
    first = store.append_event(early, "k1")
    second = store.append_event(late, "k1")
    assert second.event_id == first.event_id
    assert len(store.load_events(TRADE_ID)) == 1
    store.close()


def test_fingerprint_covers_payload_and_actor() -> None:
    base = draft_at(0)
    other_payload = make_draft(seq=1, payload=happy_drafts()[2].payload)
    assert fingerprint_of_draft(base) != fingerprint_of_draft(other_payload)
    assert fingerprint_of_draft(base) == fingerprint_of_draft(draft_at(0))


def test_commands_are_listed_in_insertion_order() -> None:
    store, _, _ = open_store()
    append_all(store, happy_drafts()[:3])
    commands = store.list_commands(TRADE_ID)
    assert [record.idempotency_key for record in commands] == ["k1", "k2", "k3"]
    assert all(len(record.event_ids) == 1 for record in commands)
    store.close()
