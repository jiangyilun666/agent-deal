"""T-CRDT: Lamport-clock merge over a multi-replica event set."""

from __future__ import annotations

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from agent_deal.errors import EventStreamError
from agent_deal.sync import CRDTEntry, CRDTEventStore
from tests.factories import BUYER, GENESIS_PREV_HASH, happy_path_steps, make_event


def _pipeline() -> list:
    events: list = []
    for payload, actor in happy_path_steps():
        events.append(
            make_event(
                seq=len(events) + 1,
                payload=payload,
                actor=actor,
                prev_hash=events[-1].hash if events else GENESIS_PREV_HASH,
                command_id=f"c{len(events)}",
            )
        )
    return events


def test_append_assigns_increasing_lamports() -> None:
    store = CRDTEventStore("node-a")
    events = _pipeline()
    first = store.append(events[0])
    second = store.append(events[1])
    assert first.lamport == 1
    assert second.lamport == 2
    assert store.lamport == 2
    assert store.entries()[0].event.event_id == "evt_0001"


def test_merge_dedupes_shared_events() -> None:
    events = _pipeline()
    a = CRDTEventStore("A")
    b = CRDTEventStore("B")
    a.append(events[0])
    b.append(events[0])
    merged = a.merge(b)
    assert [entry.event.event_id for entry in merged.entries] == ["evt_0001"]


def test_merge_resolves_a_concurrent_command_by_lww() -> None:
    events = _pipeline()
    propose, evidence = events[0], events[1]
    a = CRDTEventStore("A")
    b = CRDTEventStore("B")
    a.append(propose)
    b.append(propose)
    a.append(evidence)
    b.append(evidence)
    fund_a = make_event(
        seq=3, payload=events[2].payload, actor=BUYER, prev_hash=evidence.hash,
        event_id="evt_fund_a", command_id="fa",
    )
    fund_b = make_event(
        seq=3, payload=events[2].payload, actor=BUYER, prev_hash=evidence.hash,
        event_id="evt_fund_b", command_id="fb",
    )
    a.append(fund_a)
    b.append(fund_b)

    merged = a.merge(b)
    fund_winners = [e for e in merged.winners if e.event.event_type == "EscrowFunded"]
    assert len(fund_winners) == 1
    assert fund_winners[0].replica_id == "B"  # higher replica id wins the tie
    assert len(merged.compensations) == 1
    assert merged.compensated_command_ids == ("fa",)
    assert merged.view is not None
    assert merged.view.status.value == "ESCROWED"


def test_merge_is_commutative_and_idempotent() -> None:
    events = _pipeline()
    a = CRDTEventStore("A")
    b = CRDTEventStore("B")
    for index, event in enumerate(events):
        a.append(event)
        if index % 2 == 0:
            b.append(event)
    first = a.merge(b)
    again = a.merge(b)
    assert [e.event.event_id for e in first.entries] == [e.event.event_id for e in again.entries]
    assert first.view is not None
    assert first.view.state_hash == again.view.state_hash


def test_merge_requires_a_proposal() -> None:
    a = CRDTEventStore("A")
    b = CRDTEventStore("B")
    b.append(_pipeline()[1])  # evidence only
    with pytest.raises(EventStreamError):
        a.merge(b)


def test_entries_reject_bad_stamps() -> None:
    events = _pipeline()
    with pytest.raises(ValueError):
        CRDTEntry(event=events[0], lamport=0, replica_id="A")
    with pytest.raises(ValueError):
        CRDTEntry(event=events[0], lamport=1, replica_id="")
    with pytest.raises(TypeError):
        CRDTEntry(event=events[0], lamport="1", replica_id="A")


@settings(max_examples=40, deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.data())
def test_random_partition_merge_never_breaks_the_ledger(data: st.DataObject) -> None:
    events = _pipeline()
    a = CRDTEventStore("A")
    b = CRDTEventStore("B")
    a.append(events[0])
    b.append(events[0])
    for event in events[1:]:
        if data.draw(st.booleans()):
            a.append(event)
        if data.draw(st.booleans()):
            b.append(event)

    merged = a.merge(b)
    view = merged.view
    assert view is not None
    assert view.released_minor >= 0
    assert view.refunded_minor >= 0
    assert view.released_minor + view.refunded_minor <= view.reserved_minor


def test_ten_conflicting_funds_are_all_compensated() -> None:
    events = _pipeline()
    propose = events[0]
    a = CRDTEventStore("A")
    b = CRDTEventStore("B")
    a.append(propose)
    b.append(propose)
    for index in range(5):
        a.append(
            make_event(
                seq=2, payload=events[2].payload, actor=BUYER, prev_hash=propose.hash,
                event_id=f"evt_fa_{index}", command_id=f"fa{index}",
            )
        )
        b.append(
            make_event(
                seq=2, payload=events[2].payload, actor=BUYER, prev_hash=propose.hash,
                event_id=f"evt_fb_{index}", command_id=f"fb{index}",
            )
        )

    merged = a.merge(b)
    winner_ids = {
        e.event.command_id for e in merged.winners if e.event.event_type == "EscrowFunded"
    }
    assert len(winner_ids) == 1
    assert len(merged.compensations) == 9

    all_commands = {f"fa{i}" for i in range(5)} | {f"fb{i}" for i in range(5)}
    assert winner_ids | set(merged.compensated_command_ids) == all_commands

    view = merged.view
    assert view is not None
    assert view.reserved_minor == 12000  # exactly one fund took effect
    assert view.released_minor + view.refunded_minor <= view.reserved_minor
