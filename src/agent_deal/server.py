"""An asyncio JSON-RPC node with Prometheus ``/metrics`` and OTLP ``/traces``.

One listen socket speaks HTTP/1.1:

- ``POST /rpc`` (or ``POST /``) — JSON-RPC 2.0 request/response.
- ``GET /metrics`` — Prometheus exposition format.
- ``GET /traces`` — the OTLP-JSON export of every stored event.

This is a reference node, not a hardened gateway: there is no TLS, no auth and
no rate limiting.  Those belong in front of it (a reverse proxy or a service
mesh), which is where a real deployment would put them anyway.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from agent_deal.async_kernel import AsyncTradeNode
from agent_deal.canonical import canonical_json
from agent_deal.errors import AgentDealError
from agent_deal.models import (
    Actor,
    ArbitrationAction,
    ArtifactRef,
    Delivery,
    TradeTerms,
    format_event_time,
    parse_event_time,
)
from agent_deal.observability.otlp import OTLPExporter
from agent_deal.policies.protocol import ArbitrationDecision

__all__ = ["TradeNodeServer"]

_JSON = "application/json"
_PROM = "text/plain; version=0.0.4"


def _view_to_dict(view: Any) -> dict[str, Any]:
    data = dict(view.projection())
    data["state_hash"] = view.state_hash
    return data


def _artifact(data: dict[str, Any]) -> ArtifactRef:
    return ArtifactRef(
        path=data["path"], sha256=data["sha256"], size_bytes=int(data.get("size_bytes", 0))
    )


def _delivery(data: dict[str, Any]) -> Delivery:
    submitted = data.get("submitted_at")
    artifacts = data.get("artifacts") or [
        {
            "path": f"delivery/{data['delivery_id']}",
            "sha256": data["manifest_sha256"],
            "size_bytes": 0,
        }
    ]
    return Delivery(
        delivery_id=data["delivery_id"],
        summary=data.get("summary", ""),
        artifacts=tuple(_artifact(item) for item in artifacts),
        manifest_sha256=data["manifest_sha256"],
        evidence_refs=tuple(data.get("evidence_refs", ())),
        submitted_at=parse_event_time(submitted) if submitted else parse_event_time(
            format_event_time(parse_event_time("2024-01-01T00:00:00.000000Z"))
        ),
        commit=data.get("commit"),
    )


def _decision(data: dict[str, Any] | None) -> ArbitrationDecision | None:
    if data is None:
        return None
    return ArbitrationDecision(
        action=ArbitrationAction(data["action"]),
        seller_bps=data.get("seller_bps"),
        reason=data.get("reason", "rpc"),
    )


class TradeNodeServer:
    """A minimal HTTP/JSON-RPC front end for an :class:`AsyncTradeNode`."""

    def __init__(self, node: AsyncTradeNode, host: str = "127.0.0.1", port: int = 0) -> None:
        self._node = node
        self._host = host
        self._port = port
        self._server: asyncio.Server | None = None

    @property
    def bound_port(self) -> int:
        if self._server is None or not self._server.sockets:
            return self._port
        return int(self._server.sockets[0].getsockname()[1])

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle, self._host, self._port)
        return self.bound_port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def __aenter__(self) -> TradeNodeServer:
        await self.start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.stop()

    # -- HTTP -------------------------------------------------------------

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            method, path, body = await self._read_request(reader)
            status, content_type, payload = await self._route(method, path, body)
        except Exception as exc:  # noqa: BLE001 - never let one bad request kill the loop
            status, content_type, payload = 400, _JSON, canonical_json(
                {"error": str(exc)}
            )
        try:
            head = (
                f"HTTP/1.1 {status} OK\r\n"
                f"Content-Type: {content_type}\r\n"
                f"Content-Length: {len(payload)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("latin-1")
            writer.write(head + payload)
            await writer.drain()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:  # noqa: BLE001 - closing a dead socket is fine
                pass

    async def _read_request(self, reader: asyncio.StreamReader) -> tuple[str, str, bytes]:
        head = await reader.readuntil(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        request_line = lines[0].split(" ")
        method, path = request_line[0], request_line[1]
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                headers[name.strip().lower()] = value.strip()
        length = int(headers.get("content-length", "0") or "0")
        body = await reader.readexactly(length) if length else b""
        return method, path, body

    async def _route(self, method: str, path: str, body: bytes) -> tuple[int, str, bytes]:
        if method == "GET" and path == "/metrics":
            return 200, _PROM, self.metrics()
        if method == "GET" and path == "/traces":
            return 200, _JSON, canonical_json(self.traces())
        if method == "POST" and path in ("/", "/rpc"):
            return 200, _JSON, canonical_json(await self.rpc(body))
        return 404, _JSON, canonical_json({"error": "not found"})

    # -- JSON-RPC ---------------------------------------------------------

    async def rpc(self, body: bytes) -> dict[str, Any]:
        request = json.loads(body)
        request_id = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}
        try:
            result = await self.dispatch(method, params)
        except AgentDealError as exc:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32000, "message": str(exc),
                    "data": {"type": type(exc).__name__}},
            }
        except Exception as exc:  # noqa: BLE001 - unknown method / bad params
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601,
                "message": str(exc)}}
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    async def dispatch(self, method: str, params: dict[str, Any]) -> Any:
        node = self._node
        if method == "show":
            return _view_to_dict(node.replay(params["trade_id"]))
        if method == "events":
            return [event.to_dict() for event in node.events(params["trade_id"])]
        if method == "tick":
            return [
                {"trade_id": r.trade_id, "deadline_kind": r.deadline_kind,
                 "command_id": r.command_id, "triggered": r.triggered}
                for r in await node.tick()
            ]
        if method == "propose":
            view = await node.propose(
                trade_id=params["trade_id"],
                buyer=Actor.from_dict(params["buyer"]),
                seller=Actor.from_dict(params["seller"]),
                terms=TradeTerms.from_dict(params["terms"]),
                command_id=params.get("command_id"),
            )
            return _view_to_dict(view)
        if method == "fund":
            return _view_to_dict(await node.fund(
                trade_id=params["trade_id"], actor=Actor.from_dict(params["actor"]),
                command_id=params.get("command_id"),
            ))
        if method == "deliver":
            return _view_to_dict(await node.deliver(
                trade_id=params["trade_id"], actor=Actor.from_dict(params["actor"]),
                delivery=_delivery(params["delivery"]), command_id=params.get("command_id"),
            ))
        if method == "verify":
            return _view_to_dict(await node.verify(
                trade_id=params["trade_id"], actor=Actor.from_dict(params["actor"]),
                command_id=params.get("command_id"),
            ))
        if method == "dispute":
            return _view_to_dict(await node.dispute(
                trade_id=params["trade_id"], actor=Actor.from_dict(params["actor"]),
                reason_code=params["reason_code"], claim=params.get("claim", ""),
                command_id=params.get("command_id"),
            ))
        if method == "arbitrate":
            return _view_to_dict(await node.arbitrate(
                trade_id=params["trade_id"], actor=Actor.from_dict(params["actor"]),
                decision=_decision(params.get("decision")), command_id=params.get("command_id"),
            ))
        if method == "settle":
            return _view_to_dict(await node.settle(
                trade_id=params["trade_id"], actor=Actor.from_dict(params["actor"]),
                command_id=params.get("command_id"),
            ))
        if method == "cancel":
            return _view_to_dict(await node.cancel(
                trade_id=params["trade_id"], actor=Actor.from_dict(params["actor"]),
                reason=params["reason"], command_id=params.get("command_id"),
            ))
        raise ValueError(f"unknown JSON-RPC method {method!r}")

    # -- observability ----------------------------------------------------

    def metrics(self) -> bytes:
        store = self._node.engine._store  # noqa: SLF001 - read-only
        trades = store.list_trades()
        events = sum(len(self._node.events(trade_id)) for trade_id in trades)
        lines = [
            "# HELP agent_deal_trades_total Number of trades in the store",
            "# TYPE agent_deal_trades_total gauge",
            f"agent_deal_trades_total {len(trades)}",
            "# HELP agent_deal_events_total Number of events appended",
            "# TYPE agent_deal_events_total counter",
            f"agent_deal_events_total {events}",
        ]
        return ("\n".join(lines) + "\n").encode("utf-8")

    def traces(self) -> dict[str, Any]:
        store = self._node.engine._store  # noqa: SLF001 - read-only
        events = []
        for trade_id in store.list_trades():
            events.extend(self._node.events(trade_id))
        return OTLPExporter().export(events)
