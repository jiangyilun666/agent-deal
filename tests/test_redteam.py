"""红队测试：伪造身份、篡改消息、重放、假死、未达法定数的关键交易。"""

from __future__ import annotations

import asyncio
import json

import pytest

from agent_deal.dag import DAGStore
from agent_deal.net import (
    BFTGate,
    ConsensusEngine,
    ConsensusError,
    GossipError,
    GossipNode,
    NodeIdentity,
    PeerTrustStore,
    SignedMessage,
    sign_message,
)
from tests.test_crdt import _pipeline


def _server(trusted, **options):
    identity = NodeIdentity.generate()
    node = GossipNode(identity, DAGStore(), PeerTrustStore(trusted), **options)
    return identity, node


async def _expect_eof(reader: asyncio.StreamReader, timeout: float = 5.0) -> None:
    """The server must close the connection (read returns at EOF)."""
    try:
        await asyncio.wait_for(reader.read(), timeout)
    except TimeoutError:
        pytest.fail("server kept the connection open instead of closing it")


async def _raw_hello(port: int, identity: NodeIdentity, seq: int = 1):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    message = sign_message(identity, {"type": "hello", "port": 0}, seq)
    writer.write(json.dumps(message.to_wire()).encode() + b"\n")
    await writer.drain()
    ack = await reader.readline()
    return reader, writer, message, ack


def test_forged_node_id_is_rejected() -> None:
    async def scenario() -> None:
        _server_id, node = _server([])  # trusts nobody
        await node.start()
        rogue = NodeIdentity.generate()
        attacker = GossipNode(rogue, DAGStore(), PeerTrustStore([node.node_id]))
        try:
            with pytest.raises(GossipError):
                await attacker.peer_with(node.address)
        finally:
            await node.stop()
            await attacker.stop()

    asyncio.run(scenario())


def test_tampered_message_is_rejected() -> None:
    async def scenario() -> None:
        peer = NodeIdentity.generate()
        _server_id, node = _server(
            [peer.did], heartbeat_interval=0.05, offline_timeout=0.6
        )
        port = await node.start()
        reader, writer, _hello, ack = await _raw_hello(port, peer)
        assert ack
        try:
            forged = SignedMessage(
                sender=peer.node_id, seq=2, body={"type": "ping"},
                signature=b"\x00" * 64,
            )
            writer.write(json.dumps(forged.to_wire()).encode() + b"\n")
            await writer.drain()
            await _expect_eof(reader)
        finally:
            writer.close()
            await node.stop()

    asyncio.run(scenario())


def test_replayed_message_is_rejected() -> None:
    async def scenario() -> None:
        peer = NodeIdentity.generate()
        _server_id, node = _server(
            [peer.did], heartbeat_interval=0.05, offline_timeout=0.6
        )
        port = await node.start()
        reader, writer, hello, ack = await _raw_hello(port, peer)
        assert ack
        try:
            writer.write(json.dumps(hello.to_wire()).encode() + b"\n")  # same seq 1
            await writer.drain()
            await _expect_eof(reader)
        finally:
            writer.close()
            await node.stop()

    asyncio.run(scenario())


def test_silent_peer_is_marked_offline() -> None:
    async def scenario() -> None:
        silent = NodeIdentity.generate()
        _server_id, node = _server(
            [silent.did], heartbeat_interval=0.05, offline_timeout=0.6
        )
        port = await node.start()
        reader, writer, _hello, ack = await _raw_hello(port, silent)
        assert ack
        try:
            await asyncio.sleep(1.5)  # never answer the pings
            assert silent.node_id in node.offline
        finally:
            writer.close()
            await node.stop()

    asyncio.run(scenario())


def test_critical_fund_without_quorum_is_not_finalized() -> None:
    identity = NodeIdentity.generate()
    engine = ConsensusEngine(identity, validator_count=3, validate=lambda _p: True)
    dag = DAGStore()
    gate = BFTGate(dag, engine)
    node = _fund_node()

    with pytest.raises(ConsensusError):
        gate.add(node)  # no confirmation at all

    proposal = engine.propose(
        kind="EscrowFunded", trade_id=node.event.trade_id, payload={"amount": 12000}
    )
    lone_vote = engine.vote(proposal)
    with pytest.raises(ConsensusError):
        gate.add(node, engine.aggregate(proposal, [lone_vote]))

    # 2 of 3 votes is the quorum: now it may enter the ledger
    other = NodeIdentity.generate()
    votes = [lone_vote, engine.vote(proposal, voter_identity=other)]
    gate.add(node, engine.aggregate(proposal, votes))
    assert node.node_id in dag


def _fund_node():
    events = _pipeline()
    propose = events[0]
    fund = make_fund(propose)
    return _node_for(fund, propose)


def make_fund(propose):
    from tests.factories import funded_payload, make_event

    return make_event(
        seq=2, payload=funded_payload(), prev_hash=propose.hash,
        event_id="evt_fund", command_id="fund",
    )


def _node_for(event, parent):
    from agent_deal.dag import DAGNode

    return DAGNode(event=event, parents=(parent.hash,))
