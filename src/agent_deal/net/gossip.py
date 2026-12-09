"""Authenticated long-lived P2P gossip over asyncio TCP.

V6 opened a fresh TCP connection per message.  V7 keeps **one persistent
connection per peer** and authenticates everything:

- a node's id is a ``did:key`` derived from its Ed25519 key, so a signature can
  be checked against the id it claims;
- every message is a :class:`SignedMessage` with a monotonic ``seq``; a bad
  signature or a replayed seq closes the connection;
- a peer must be in the node's :class:`PeerTrustStore` before it is accepted;
- an application-level ping/pong runs every ``heartbeat_interval`` seconds, and
  a peer silent for ``offline_timeout`` is marked offline (half-open detection).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time

from agent_deal.dag import DAGNode, DAGStore
from agent_deal.events.envelope import TradeEvent
from agent_deal.net.identity import NodeIdentity, PeerTrustStore
from agent_deal.net.message import (
    MessageError,
    ReplayGuard,
    SignedMessage,
    sign_message,
    verify_message,
)

__all__ = ["GossipError", "GossipNode", "PeerConnection", "decode_node", "encode_node"]


class GossipError(Exception):
    """A peer is untrusted, a message is forged, or the link is broken."""


def encode_node(node: DAGNode) -> dict:
    return {"event": node.event.to_dict(), "parents": list(node.parents)}


def decode_node(data: dict) -> DAGNode:
    try:
        event = TradeEvent.from_dict(data["event"])
        parents = tuple(str(parent) for parent in data["parents"])
    except (KeyError, TypeError, ValueError) as exc:
        raise GossipError(f"malformed node: {exc}") from exc
    return DAGNode(event=event, parents=parents)


async def _read_message(reader: asyncio.StreamReader) -> SignedMessage:
    line = await reader.readline()
    if not line:
        raise GossipError("connection closed by peer")
    try:
        payload = json.loads(line)
    except json.JSONDecodeError as exc:
        raise GossipError("peer sent invalid JSON") from exc
    return SignedMessage.from_wire(payload)


class PeerConnection:
    """One persistent, authenticated TCP connection to a peer."""

    def __init__(
        self,
        node: GossipNode,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        peer_did: str,
        peer_address: str,
    ) -> None:
        self._node = node
        self._reader = reader
        self._writer = writer
        self.peer_did = peer_did
        self.peer_address = peer_address
        self.last_seen = time.monotonic()
        self._closed = False

    async def send(self, message: SignedMessage) -> None:
        if self._closed:
            raise GossipError("connection is closed")
        try:
            self._writer.write(json.dumps(message.to_wire()).encode() + b"\n")
            await self._writer.drain()
        except (ConnectionError, OSError) as exc:
            self._closed = True
            raise GossipError(f"cannot send to {self.peer_did}: {exc}") from exc

    async def run(self) -> None:
        try:
            while not self._closed:
                message = await _read_message(self._reader)
                self._node._ingest(self, message)  # noqa: SLF001 - same module
        except (GossipError, MessageError, asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            await self.close()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._writer.close()
        with contextlib.suppress(Exception):
            await self._writer.wait_closed()


class GossipNode:
    """A trust-gated, authenticated P2P participant owning one DAG."""

    def __init__(
        self,
        identity: NodeIdentity,
        dag: DAGStore,
        trust: PeerTrustStore,
        host: str = "127.0.0.1",
        port: int = 0,
        *,
        heartbeat_interval: float = 5.0,
        offline_timeout: float = 15.0,
    ) -> None:
        if offline_timeout <= heartbeat_interval:
            raise ValueError("offline_timeout must exceed heartbeat_interval")
        self.identity = identity
        self.dag = dag
        self.trust = trust
        self._host = host
        self._port = port
        self._heartbeat_interval = heartbeat_interval
        self._offline_timeout = offline_timeout
        self._server: asyncio.Server | None = None
        self._conns: dict[str, PeerConnection] = {}
        self._seq = 0
        self._replay = ReplayGuard()
        self.offline: set[str] = set()
        self._stopping = False
        self._heartbeat_task: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()

    # -- lifecycle --------------------------------------------------------

    @property
    def node_id(self) -> str:
        return self.identity.node_id

    @property
    def address(self) -> str:
        return f"{self._host}:{self.bound_port}"

    @property
    def bound_port(self) -> int:
        if self._server is None or not self._server.sockets:
            return self._port
        return int(self._server.sockets[0].getsockname()[1])

    @property
    def peers(self) -> tuple[str, ...]:
        return tuple(sorted(self._conns))

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle_connection, self._host, self._port)
        self._stopping = False
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        return self.bound_port

    async def stop(self) -> None:
        """Tear the node down; teardown never raises (it must not mask a test)."""
        self._stopping = True
        heartbeat, self._heartbeat_task = self._heartbeat_task, None
        if heartbeat is not None:
            heartbeat.cancel()
            with contextlib.suppress(BaseException):
                await heartbeat
        for connection in list(self._conns.values()):
            with contextlib.suppress(BaseException):
                await connection.close()
        self._conns.clear()
        if self._tasks:
            with contextlib.suppress(BaseException):
                await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(BaseException):
                await self._server.wait_closed()
            self._server = None

    async def __aenter__(self) -> GossipNode:
        await self.start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.stop()

    # -- signing / reading ------------------------------------------------

    def _sign(self, body: dict) -> SignedMessage:
        self._seq += 1
        return sign_message(self.identity, body, self._seq)

    def _ingest(self, connection: PeerConnection, message: SignedMessage) -> None:
        """Verify a message, enforce anti-replay, then dispatch it."""
        verify_message(message)
        if message.sender != connection.peer_did:
            raise MessageError("message sender does not match the connection")
        self._replay.accept(message.sender, message.seq)
        connection.last_seen = time.monotonic()
        kind = message.body.get("type")
        if kind in ("ping", "pong", "hello_ack"):
            return
        if kind == "announce":
            node = decode_node(message.body["node"])
            is_new = node.node_id not in self.dag
            self.dag.add(node)
            if is_new:
                self.dag.compensate()
                asyncio.create_task(self._forward(connection, node))
            return
        if kind == "sync_response":
            for item in message.body.get("nodes", ()):
                self.dag.add(decode_node(item))
            self.dag.compensate()
            return
        if kind == "sync_request":
            asyncio.create_task(self._reply_sync(connection))
            return
        raise MessageError(f"unknown message type {kind!r}")

    async def _forward(self, origin: PeerConnection, node: DAGNode) -> None:
        for connection in list(self._conns.values()):
            if connection is origin:
                continue
            with contextlib.suppress(GossipError):
                await connection.send(self._sign({"type": "announce", "node": encode_node(node)}))

    async def _reply_sync(self, connection: PeerConnection) -> None:
        nodes = [encode_node(node) for node in self.dag.topological_order()]
        with contextlib.suppress(GossipError):
            await connection.send(self._sign({"type": "sync_response", "nodes": nodes}))

    # -- client side ------------------------------------------------------

    async def peer_with(self, address: str) -> str:
        """Dial a peer, authenticate both ways, and keep the connection."""
        host, _, port_text = address.rpartition(":")
        try:
            port = int(port_text)
        except ValueError as exc:
            raise GossipError(f"bad address {address!r}") from exc
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), 5.0
            )
        except Exception as exc:  # noqa: BLE001 - any dial failure is unreachable
            raise GossipError(f"cannot reach {address}: {exc}") from exc
        try:
            writer.write(
                json.dumps(
                    self._sign({"type": "hello", "port": self.bound_port}).to_wire()
                ).encode()
                + b"\n"
            )
            await writer.drain()
            ack = await _read_message(reader)
            verify_message(ack)
            if ack.body.get("type") != "hello_ack":
                raise GossipError("peer did not answer with a hello_ack")
            if not self.trust.is_trusted(ack.sender):
                raise GossipError(f"peer {ack.sender} is not trusted")
            self._replay.accept(ack.sender, ack.seq)
            peer_port = int(ack.body.get("port", port))
            connection = PeerConnection(
                self, reader, writer, ack.sender, f"{host}:{peer_port}"
            )
            self._conns[ack.sender] = connection
            self.offline.discard(ack.sender)
            task = asyncio.create_task(connection.run())
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            return ack.sender
        except Exception:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            raise

    async def announce(self, node: DAGNode) -> tuple[str, ...]:
        """Push ``node`` and every ancestor we hold to all peers."""
        pushed: set[str] = set()
        for current in self._ancestors(node):
            body = {"type": "announce", "node": encode_node(current)}
            for peer_did, connection in list(self._conns.items()):
                try:
                    await connection.send(self._sign(body))
                except GossipError:
                    self.offline.add(peer_did)
                    self._conns.pop(peer_did, None)
                    continue
                pushed.add(current.node_id)
        return tuple(sorted(pushed))

    def _ancestors(self, node: DAGNode) -> list[DAGNode]:
        collected: list[DAGNode] = []
        seen: set[str] = set()
        stack = [node]
        while stack:
            current = stack.pop()
            if current.node_id in seen:
                continue
            seen.add(current.node_id)
            collected.append(current)
            for parent in current.parents:
                if parent in self.dag and parent not in seen:
                    stack.append(self.dag.get(parent))
        collected.sort(key=lambda item: item.event.seq)
        return collected

    async def sync_with(self, address: str) -> None:
        """Ask a peer for its full graph over the existing connection."""
        for connection in self._conns.values():
            if connection.peer_address == address:
                await connection.send(self._sign({"type": "sync_request"}))
                return
        raise GossipError(f"no connection to {address}")

    # -- server side ------------------------------------------------------

    async def _handle_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        connection: PeerConnection | None = None
        try:
            hello = await _read_message(reader)
            verify_message(hello)
            if hello.body.get("type") != "hello":
                raise GossipError("expected a hello")
            if not self.trust.is_trusted(hello.sender):
                raise GossipError(f"untrusted peer {hello.sender}")
            self._replay.accept(hello.sender, hello.seq)
            peer_host = str(writer.get_extra_info("peername")[0])
            peer_port = int(hello.body.get("port", 0))
            connection = PeerConnection(
                self, reader, writer, hello.sender, f"{peer_host}:{peer_port}"
            )
            self._conns[hello.sender] = connection
            self.offline.discard(hello.sender)
            await connection.send(self._sign({"type": "hello_ack", "port": self.bound_port}))
            task = asyncio.create_task(connection.run())
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            await task
        except Exception:  # noqa: BLE001 - a rejected peer must not kill the server
            if connection is not None:
                await connection.close()
            else:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()

    # -- heartbeat --------------------------------------------------------

    async def _heartbeat_loop(self) -> None:
        try:
            await self._heartbeat_cycles()
        except asyncio.CancelledError:
            return

    async def _heartbeat_cycles(self) -> None:
        while not self._stopping:
            await asyncio.sleep(self._heartbeat_interval)
            now = time.monotonic()
            for peer_did, connection in list(self._conns.items()):
                if now - connection.last_seen > self._offline_timeout:
                    self.offline.add(peer_did)
                    self._conns.pop(peer_did, None)
                    await connection.close()
                    continue
                try:
                    await connection.send(self._sign({"type": "ping"}))
                except GossipError:
                    self.offline.add(peer_did)
                    self._conns.pop(peer_did, None)
                    await connection.close()
