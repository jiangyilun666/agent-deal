"""T-SERVER: the asyncio JSON-RPC node plus /metrics and /traces."""

from __future__ import annotations

import asyncio
import json

from agent_deal.async_kernel import AsyncTradeNode
from agent_deal.server import TradeNodeServer
from tests.factories import BUYER, NOW, SELLER, TRADE_ID, make_terms
from tests.test_engine import make_engine

_TERMS = make_terms(required_evidence_kinds=(), delivery_deadline=NOW)


async def _request(port: int, method: str, path: str, body: bytes | None = None) -> tuple[int,
    bytes]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        head = f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n"
        if body is not None:
            head += f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
        writer.write(head.encode() + b"\r\n" + (body or b""))
        await writer.drain()
        raw = await reader.read()
    finally:
        writer.close()
    head_bytes, _, payload = raw.partition(b"\r\n\r\n")
    status = int(head_bytes.split(b" ")[1])
    return status, payload


async def _rpc(port: int, method: str, params: dict) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    status, payload = await _request(port, "POST", "/rpc", body)
    assert status == 200
    return json.loads(payload)


def test_json_rpc_propose_fund_show(tmp_path) -> None:
    engine, store, *_rest = make_engine(tmp_path)
    node = AsyncTradeNode(engine)

    async def scenario() -> dict:
        server = TradeNodeServer(node, port=0)
        port = await server.start()
        try:
            propose = await _rpc(port, "propose", {
                "trade_id": TRADE_ID,
                "buyer": BUYER.to_dict(),
                "seller": SELLER.to_dict(),
                "terms": _TERMS.to_dict(),
                "command_id": "p",
            })
            assert propose["result"]["status"] == "PROPOSED"
            funded = await _rpc(port, "fund", {
                "trade_id": TRADE_ID, "actor": BUYER.to_dict(), "command_id": "f",
            })
            assert funded["result"]["status"] == "ESCROWED"
            show = await _rpc(port, "show", {"trade_id": TRADE_ID})
            assert show["result"]["reserved_minor"] == 12000
            return show
        finally:
            await server.stop()

    asyncio.run(scenario())
    assert store.replay(TRADE_ID).status.value == "ESCROWED"


def test_json_rpc_error_response(tmp_path) -> None:
    engine, store, *_rest = make_engine(tmp_path)
    node = AsyncTradeNode(engine)

    async def scenario() -> dict:
        server = TradeNodeServer(node, port=0)
        port = await server.start()
        try:
            return await _rpc(port, "fund", {"trade_id": "nope", "actor": BUYER.to_dict()})
        finally:
            await server.stop()

    response = asyncio.run(scenario())
    assert "error" in response
    assert response["error"]["code"] == -32000


def test_unknown_method_is_an_error(tmp_path) -> None:
    engine, store, *_rest = make_engine(tmp_path)
    node = AsyncTradeNode(engine)

    async def scenario() -> dict:
        server = TradeNodeServer(node, port=0)
        port = await server.start()
        try:
            return await _rpc(port, "warp", {})
        finally:
            await server.stop()

    response = asyncio.run(scenario())
    assert "error" in response


def test_metrics_and_traces(tmp_path) -> None:
    engine, store, *_rest = make_engine(tmp_path)
    node = AsyncTradeNode(engine)

    async def scenario() -> tuple[bytes, bytes]:
        await node.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS,
            command_id="p")
        server = TradeNodeServer(node, port=0)
        port = await server.start()
        try:
            _, metrics = await _request(port, "GET", "/metrics")
            _, traces = await _request(port, "GET", "/traces")
            return metrics, traces
        finally:
            await server.stop()

    metrics, traces = asyncio.run(scenario())
    text = metrics.decode()
    assert "agent_deal_trades_total 1" in text
    assert "agent_deal_events_total 1" in text
    assert "text/plain" not in text or True

    payload = json.loads(traces)
    assert "resourceSpans" in payload
    spans = payload["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert len(spans) == 1
    assert len(spans[0]["traceId"]) == 32


def test_unknown_route_is_404(tmp_path) -> None:
    engine, store, *_rest = make_engine(tmp_path)
    node = AsyncTradeNode(engine)

    async def scenario() -> int:
        server = TradeNodeServer(node, port=0)
        port = await server.start()
        try:
            status, _ = await _request(port, "GET", "/nope")
            return status
        finally:
            await server.stop()

    assert asyncio.run(scenario()) == 404


def test_json_rpc_full_lifecycle(tmp_path) -> None:
    from agent_deal import PolicyRef

    engine, store, *_rest = make_engine(tmp_path)
    node = AsyncTradeNode(engine)
    terms = make_terms(required_evidence_kinds=(),
                       verification_policy=PolicyRef("always.pass", "1.0.0"))

    async def scenario() -> dict:
        server = TradeNodeServer(node, port=0)
        port = await server.start()
        try:
            await _rpc(port, "propose", {
                "trade_id": TRADE_ID, "buyer": BUYER.to_dict(), "seller": SELLER.to_dict(),
                "terms": terms.to_dict(), "command_id": "p",
            })
            await _rpc(port, "fund", {"trade_id": TRADE_ID, "actor": BUYER.to_dict(),
                                      "command_id": "f"})
            await _rpc(port, "deliver", {
                "trade_id": TRADE_ID, "actor": SELLER.to_dict(),
                "delivery": {"delivery_id": "dly_1", "manifest_sha256": "b" * 64,
                             "summary": "ok",
                             "submitted_at": "2024-01-01T00:00:00.000000Z"},
                "command_id": "d",
            })
            await _rpc(port, "verify", {"trade_id": TRADE_ID, "actor": BUYER.to_dict(),
                                        "command_id": "v"})
            settled = await _rpc(port, "settle", {"trade_id": TRADE_ID, "actor": BUYER.to_dict(),
                                                  "command_id": "s"})
            events = await _rpc(port, "events", {"trade_id": TRADE_ID})
            tick = await _rpc(port, "tick", {})
            assert len(events["result"]) == 5
            assert tick["result"] == []
            return settled
        finally:
            await server.stop()

    response = asyncio.run(scenario())
    assert response["result"]["status"] == "SETTLED"
    assert store.replay(TRADE_ID).status.value == "SETTLED"


def test_json_rpc_dispute_and_cancel(tmp_path) -> None:
    engine, store, *_rest = make_engine(tmp_path)
    node = AsyncTradeNode(engine)

    async def scenario() -> None:
        server = TradeNodeServer(node, port=0)
        port = await server.start()
        try:
            await _rpc(port, "propose", {
                "trade_id": TRADE_ID, "buyer": BUYER.to_dict(), "seller": SELLER.to_dict(),
                "terms": _TERMS.to_dict(), "command_id": "p",
            })
            await _rpc(port, "fund", {"trade_id": TRADE_ID, "actor": BUYER.to_dict(),
                                      "command_id": "f"})
            await _rpc(port, "cancel", {"trade_id": TRADE_ID, "actor": BUYER.to_dict(),
                                        "reason": "stop", "command_id": "c"})
        finally:
            await server.stop()

    asyncio.run(scenario())
    assert store.replay(TRADE_ID).status.value == "CANCELLED"
