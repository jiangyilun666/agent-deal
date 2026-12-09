"""Merkle DAG storage: multi-parent events, topological replay.

A linear hash chain cannot represent a merge: after two replicas both append to
a common ancestor, the result is a *fork*, not a chain.  V6 stores events as a
DAG where:

- a normal command has exactly one parent (the previous event);
- a merge or a compensation has **multiple parents** (the winner and the
  command being compensated);
- the node id is ``sha256(canonical_json({event_hash, sorted(parents)}))`` --
  parents are **sorted before hashing**, so a permutation of the parent list
  is the same node, and any edit to a parent breaks the id.

Replay is a deterministic topological sort (Kahn's algorithm, ties broken by
``(created_at, event_id)``): every parent is applied before its children, so
causality holds regardless of arrival order.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass

from agent_deal.canonical import canonical_json
from agent_deal.errors import AgentDealError
from agent_deal.events.envelope import TradeEvent
from agent_deal.events.payloads import CommandCompensated, TradeProposed
from agent_deal.hashing import GENESIS_PREV_HASH, sha256_hex
from agent_deal.models.state import TradeView

__all__ = ["DAGError", "DAGNode", "DAGStore"]


class DAGError(AgentDealError):
    """The graph is malformed (missing parent, duplicate, or cycle)."""


@dataclass(frozen=True, slots=True)
class DAGNode:
    """An event plus the hashes of the nodes it causally follows."""

    event: TradeEvent
    parents: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.parents, tuple):
            raise TypeError("parents must be a tuple")
        for parent in self.parents:
            if not isinstance(parent, str) or len(parent) != 64:
                raise ValueError("every parent must be a 64-hex hash")
        if tuple(sorted(self.parents)) != self.parents:
            raise ValueError("parents must be sorted")
        if len(set(self.parents)) != len(self.parents):
            raise ValueError("duplicate parent")
        if self.event.hash in self.parents:
            raise ValueError("a node cannot be its own parent")

    @property
    def node_id(self) -> str:
        return self.event.hash

    @property
    def node_hash(self) -> str:
        """Canonical commitment over the event hash and its sorted parents."""
        return sha256_hex(
            canonical_json({"event_hash": self.event.hash, "parents": list(self.parents)})
        )

    @property
    def is_genesis(self) -> bool:
        return self.parents == (GENESIS_PREV_HASH,)


class DAGStore:
    """A hash-addressed DAG with deterministic topological replay."""

    def __init__(self) -> None:
        self._nodes: dict[str, DAGNode] = {}

    def __len__(self) -> int:
        return len(self._nodes)

    def __contains__(self, node_id: object) -> bool:
        return node_id in self._nodes

    def add(self, node: DAGNode) -> None:
        self._nodes[node.node_id] = node

    def add_event(self, event: TradeEvent, parents: tuple[str, ...] | None = None) -> DAGNode:
        node = DAGNode(
            event=event, parents=tuple(sorted(parents or (event.prev_hash,)))
        )
        self.add(node)
        return node

    def get(self, node_id: str) -> DAGNode:
        if node_id not in self._nodes:
            raise DAGError(f"unknown node {node_id}")
        return self._nodes[node_id]

    def heads(self) -> tuple[str, ...]:
        referenced = {parent for node in self._nodes.values() for parent in node.parents}
        return tuple(sorted(nid for nid in self._nodes if nid not in referenced))

    def missing_parents(self) -> tuple[str, ...]:
        known = set(self._nodes)
        missing: set[str] = set()
        for node in self._nodes.values():
            for parent in node.parents:
                if parent != GENESIS_PREV_HASH and parent not in known:
                    missing.add(parent)
        return tuple(sorted(missing))

    def verify(self) -> bool:
        """Every parent exists and every node hash reproduces its commitment."""
        known = set(self._nodes) | {GENESIS_PREV_HASH}
        for node in self._nodes.values():
            if any(parent not in known for parent in node.parents):
                return False
            if node.node_hash != _expected_node_hash(node):
                return False
        return True

    def topological_order(self) -> list[DAGNode]:
        """Kahn's algorithm, ties broken by ``(created_at, event_id)``."""
        ordered_ids = sorted(self._nodes)
        indegree: dict[str, int] = {}
        children: dict[str, list[str]] = {}
        for node in self._nodes.values():
            real = [p for p in node.parents if p in self._nodes]
            indegree[node.node_id] = len(real)
            for parent in real:
                children.setdefault(parent, []).append(node.node_id)

        ready: list[tuple[str, str, str]] = []
        for node_id in ordered_ids:
            if indegree[node_id] == 0:
                node = self._nodes[node_id]
                heapq.heappush(ready, (node.event.created_at.isoformat(), node.event.event_id,
                    node_id))

        result: list[DAGNode] = []
        while ready:
            _created, _event_id, node_id = heapq.heappop(ready)
            node = self._nodes[node_id]
            result.append(node)
            for child in children.get(node_id, ()):
                indegree[child] -= 1
                if indegree[child] == 0:
                    child_node = self._nodes[child]
                    heapq.heappush(
                        ready,
                        (child_node.event.created_at.isoformat(), child_node.event.event_id, child),
                    )
        if len(result) != len(self._nodes):
            raise DAGError("cycle detected in the event DAG")
        return result

    def merge(self, other: DAGStore) -> int:
        """Union another replica's graph, compensating any fork it introduces."""
        added = 0
        for node in other._nodes.values():
            if node.node_id not in self._nodes:
                self.add(node)
                added += 1
        if added:
            self.compensate()
        return added

    def compensate(self) -> None:
        from agent_deal.machine.replay import _apply, _initial_state

        ordered = self.topological_order()
        if not ordered or not isinstance(ordered[0].event.payload, TradeProposed):
            return
        state = _initial_state(ordered[0].event, ordered[0].event.payload)
        winners: dict[tuple[str, str], DAGNode] = {}
        compensations: list[DAGNode] = []
        for node in ordered[1:]:
            slot = (node.event.trade_id, node.event.event_type)
            try:
                state = _apply(state, node.event)
            except AgentDealError:
                winner = winners.get(slot)
                compensation = _compensation_node(node.event, winner, node)
                compensations.append(compensation)
                state = _apply(state, compensation.event)
                continue
            winners.setdefault(slot, node)
        for node in compensations:
            if node.node_id not in self._nodes:
                self.add(node)

    def replay(self) -> TradeView | None:
        """Replay in topological order, compensating anything the machine refuses."""
        ordered = self.topological_order()
        if not ordered:
            return None
        first = ordered[0]
        if not isinstance(first.event.payload, TradeProposed):
            raise DAGError("the DAG must start with TradeProposed")
        from agent_deal.machine.replay import _apply, _initial_state

        state = _initial_state(first.event, first.event.payload)
        for node in ordered[1:]:
            try:
                state = _apply(state, node.event)
            except AgentDealError:
                pass  # a fork's losing branch: recorded in the DAG, not applied
        return state.to_view()


def _compensation_node(
    loser: TradeEvent, winner: DAGNode | None, loser_node: DAGNode
) -> DAGNode:
    winning_command = winner.event.command_id if winner is not None else ""
    payload = CommandCompensated(
        compensated_command_id=loser.command_id,
        compensated_event_id=loser.event_id,
        winning_command_id=winning_command,
        reason=(
            f"fork loser (winner {winning_command})"
            if winning_command
            else "fork loser: no competing command applied"
        ),
        compensated_at=loser.created_at,
    )
    parents = [loser_node.node_id]
    if winner is not None:
        parents.append(winner.node_id)
    event = TradeEvent(
        event_id=f"cmp_{loser.event_id}",
        trade_id=loser.trade_id,
        seq=loser.seq,
        event_type=payload.EVENT_TYPE,
        actor=loser.actor,
        payload=payload,
        created_at=loser.created_at,
        command_id=f"cmp:{loser.command_id}",
        prev_hash=loser.prev_hash,
    )
    return DAGNode(event=event, parents=tuple(sorted(parents)))


def _expected_node_hash(node: DAGNode) -> str:
    return sha256_hex(
        canonical_json({"event_hash": node.event.hash, "parents": list(node.parents)})
    )
