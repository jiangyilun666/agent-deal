"""T-DAG: multi-parent Merkle DAG, topological replay and fork compensation."""

from __future__ import annotations

import pytest

from agent_deal.dag import DAGError, DAGNode, DAGStore
from agent_deal.events.payloads import CommandCompensated
from agent_deal.hashing import GENESIS_PREV_HASH
from agent_deal.machine.replay import replay
from tests.factories import funded_payload, make_event
from tests.test_crdt import _pipeline


def _linear() -> tuple[DAGStore, list]:
    events = _pipeline()
    store = DAGStore()
    prev = GENESIS_PREV_HASH
    for event in events:
        store.add_event(event, parents=(prev,))
        prev = event.hash
    return store, events


def test_linear_chain_has_one_head() -> None:
    store, events = _linear()
    assert len(store) == len(events)
    assert store.heads() == (events[-1].hash,)
    assert store.missing_parents() == ()
    assert store.verify() is True


def test_topological_order_respects_parents() -> None:
    store, events = _linear()
    order = [node.event.event_id for node in store.topological_order()]
    assert order == [event.event_id for event in events]


def test_replay_matches_the_linear_replay() -> None:
    store, events = _linear()
    assert store.replay().state_hash == replay(events).state_hash


def test_node_hash_covers_sorted_parents() -> None:
    events = _pipeline()
    left = tuple(sorted(("a" * 64, "b" * 64)))
    right = tuple(sorted(("b" * 64, "a" * 64)))
    assert DAGNode(events[1], left).node_hash == DAGNode(events[1], right).node_hash
    with pytest.raises(ValueError):
        DAGNode(events[1], ("b" * 64, "a" * 64))  # unsorted


def test_missing_parent_is_detected() -> None:
    store = DAGStore()
    events = _pipeline()
    store.add_event(events[1], parents=(events[0].hash,))
    assert store.missing_parents() == (events[0].hash,)
    assert store.verify() is False


def test_merge_compensates_a_fork() -> None:
    events = _pipeline()
    propose = events[0]
    left = DAGStore()
    right = DAGStore()
    left.add_event(propose, parents=(GENESIS_PREV_HASH,))
    right.add_event(propose, parents=(GENESIS_PREV_HASH,))
    fund_a = make_event(
        seq=2, payload=funded_payload(), prev_hash=propose.hash,
        event_id="evt_fa", command_id="fa",
    )
    fund_b = make_event(
        seq=2, payload=funded_payload(), prev_hash=propose.hash,
        event_id="evt_fb", command_id="fb",
    )
    left.add_event(fund_a, parents=(propose.hash,))
    right.add_event(fund_b, parents=(propose.hash,))

    assert left.merge(right) == 1
    compensations = [
        node for node in left.topological_order()
        if isinstance(node.event.payload, CommandCompensated)
    ]
    assert len(compensations) == 1
    assert len(compensations[0].parents) == 2  # the winner AND the loser
    view = left.replay()
    assert view is not None
    assert view.reserved_minor == 12000


def test_unknown_node_raises() -> None:
    with pytest.raises(DAGError):
        DAGStore().get("0" * 64)


def test_duplicate_parents_rejected() -> None:
    events = _pipeline()
    with pytest.raises(ValueError):
        DAGNode(events[1], ("a" * 64, "a" * 64))
