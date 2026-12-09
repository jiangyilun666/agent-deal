"""Chaos test: three real P2P nodes, a partition, a fork, and convergence."""

from __future__ import annotations

import asyncio

from agent_deal.dag import DAGStore
from agent_deal.events.payloads import CommandCompensated
from agent_deal.hashing import GENESIS_PREV_HASH
from agent_deal.merkle import MerkleLog
from agent_deal.net import GossipNode, NodeIdentity, PeerTrustStore, sign_tree_head
from tests.factories import funded_payload, make_event
from tests.test_crdt import _pipeline


def _log(dag: DAGStore) -> MerkleLog:
    log = MerkleLog()
    for node in dag.topological_order():
        log.append(node.event.hash)
    return log


def test_three_nodes_converge_after_partition() -> None:
    async def scenario() -> None:
        da, db, dc = NodeIdentity.generate(), NodeIdentity.generate(), NodeIdentity.generate()
        a = GossipNode(da, DAGStore(), PeerTrustStore([db.did, dc.did]))
        b = GossipNode(db, DAGStore(), PeerTrustStore([da.did, dc.did]))
        c = GossipNode(dc, DAGStore(), PeerTrustStore([da.did, db.did]))
        await a.start()
        await b.start()
        await c.start()
        try:
            # one dialer per pair: A -> B and C -> B (B accepts both)
            await a.peer_with(b.address)
            await c.peer_with(b.address)

            events = _pipeline()
            propose = events[0]
            a.dag.add_event(propose, parents=(GENESIS_PREV_HASH,))
            await a.announce(a.dag.get(propose.hash))
            await asyncio.sleep(1.0)
            assert propose.hash in b.dag
            assert propose.hash in c.dag

            fund_a = make_event(
                seq=2, payload=funded_payload(), prev_hash=propose.hash,
                event_id="evt_fa", command_id="fa",
            )
            fund_c = make_event(
                seq=2, payload=funded_payload(), prev_hash=propose.hash,
                event_id="evt_fc", command_id="fc",
            )
            a.dag.add_event(fund_a, parents=(propose.hash,))
            c.dag.add_event(fund_c, parents=(propose.hash,))
            assert fund_a.hash not in c.dag
            assert fund_c.hash not in a.dag

            await a.announce(a.dag.get(fund_a.hash))
            await c.announce(c.dag.get(fund_c.hash))
            await asyncio.sleep(1.0)
            await a.sync_with(b.address)
            await c.sync_with(b.address)

            converged = False
            for _attempt in range(40):
                await a.sync_with(b.address)
                await c.sync_with(b.address)
                await asyncio.sleep(0.2)
                if set(a.dag._nodes) == set(b.dag._nodes) == set(c.dag._nodes):  # noqa: SLF001
                    converged = True
                    break
            assert converged, "nodes did not converge"
            assert _log(a.dag).root == _log(b.dag).root == _log(c.dag).root
            assert a.dag.replay().state_hash == b.dag.replay().state_hash
            assert a.dag.replay().state_hash == c.dag.replay().state_hash

            compensations = [
                node for node in a.dag.topological_order()
                if isinstance(node.event.payload, CommandCompensated)
            ]
            assert len(compensations) == 1
            view = a.dag.replay()
            assert view.reserved_minor == 12000
            assert view.released_minor + view.refunded_minor <= view.reserved_minor

            heads = {
                "A": sign_tree_head("A", bytes(range(32)), _log(a.dag)),
                "B": sign_tree_head("B", bytes(range(1, 33)), _log(b.dag)),
                "C": sign_tree_head("C", bytes(range(2, 34)), _log(c.dag)),
            }
            assert len({head.root_hash for head in heads.values()}) == 1
        finally:
            await a.stop()
            await b.stop()
            await c.stop()

    asyncio.run(scenario())
