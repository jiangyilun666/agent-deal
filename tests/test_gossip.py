"""T-GOSSIP: authenticated long-lived TCP gossip between nodes."""

from __future__ import annotations

import asyncio

import pytest

from agent_deal.dag import DAGStore
from agent_deal.hashing import GENESIS_PREV_HASH
from agent_deal.net import GossipError, GossipNode, NodeIdentity, PeerTrustStore
from tests.test_crdt import _pipeline


def _pair():
    a_id = NodeIdentity.generate()
    b_id = NodeIdentity.generate()
    a = GossipNode(a_id, DAGStore(), PeerTrustStore([b_id.did]))
    b = GossipNode(b_id, DAGStore(), PeerTrustStore([a_id.did]))
    return a, b


def test_two_nodes_announce_and_sync() -> None:
    async def scenario() -> None:
        a, b = _pair()
        await a.start()
        await b.start()
        try:
            await a.peer_with(b.address)
            events = _pipeline()
            a.dag.add_event(events[0], parents=(GENESIS_PREV_HASH,))
            await a.announce(a.dag.get(events[0].hash))
            await asyncio.sleep(1.0)
            assert events[0].hash in b.dag

            a.dag.add_event(events[1], parents=(events[0].hash,))
            await b.sync_with(a.address)
            await asyncio.sleep(1.0)
            assert len(b.dag) == 2
        finally:
            await a.stop()
            await b.stop()

    asyncio.run(scenario())


def test_peer_identity_is_a_did_key() -> None:
    a, b = _pair()
    assert a.node_id.startswith("did:key:z6Mk")
    assert a.node_id != b.node_id


def test_bad_address_is_rejected() -> None:
    async def scenario() -> None:
        a, _b = _pair()
        await a.start()
        try:
            with pytest.raises(GossipError):
                await a.peer_with("not-an-address")
        finally:
            await a.stop()

    asyncio.run(scenario())


def test_sync_without_a_connection_raises() -> None:
    async def scenario() -> None:
        a, _b = _pair()
        await a.start()
        try:
            with pytest.raises(GossipError):
                await a.sync_with("127.0.0.1:1")
        finally:
            await a.stop()

    asyncio.run(scenario())
