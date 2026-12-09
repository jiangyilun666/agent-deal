"""Export the stored event stream as OTLP-JSON.

This is the human-readable JSON encoding of OTLP (``resourceSpans`` →
``scopeSpans`` → ``spans``) that Datadog, Jaeger and the OpenTelemetry Collector
all accept.  It is hand-written to keep the library at zero runtime
dependencies; it is **not** the protobuf/gRPC wire format.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from agent_deal.events.envelope import SPAN_ID_HEX_LEN, TRACE_ID_HEX_LEN, TradeEvent

__all__ = ["OTLPExporter"]

_SPAN_KIND_PRODUCER = 1
_STATUS_OK = 1
_STATUS_ERROR = 2


def _unix_nano(moment: object) -> int:
    return int(moment.timestamp() * 1_000_000_000)  # type: ignore[attr-defined]


def _fallback_trace_id(event: TradeEvent) -> str:
    return event.trace_id or event.hash[:TRACE_ID_HEX_LEN]


def _fallback_span_id(event: TradeEvent) -> str:
    return event.span_id or event.hash[:SPAN_ID_HEX_LEN]


class OTLPExporter:
    """Map every stored event to an OTLP span under one resource."""

    __slots__ = ("_service_name", "_service_version")

    def __init__(self, service_name: str = "agent-deal", service_version: str = "0.2.0") -> None:
        self._service_name = service_name
        self._service_version = service_version

    def resource(self) -> dict[str, Any]:
        return {
            "attributes": [
                {"key": "service.name", "value": {"stringValue": self._service_name}},
                {"key": "service.version", "value": {"stringValue": self._service_version}},
                {"key": "telemetry.sdk.language", "value": {"stringValue": "python"}},
            ]
        }

    def span(self, event: TradeEvent) -> dict[str, Any]:
        failed = event.event_type in ("VerificationFailed", "TradeCancelled")
        return {
            "traceId": _fallback_trace_id(event),
            "spanId": _fallback_span_id(event),
            "name": event.event_type,
            "kind": _SPAN_KIND_PRODUCER,
            "startTimeUnixNano": str(_unix_nano(event.created_at)),
            "endTimeUnixNano": str(_unix_nano(event.created_at)),
            "attributes": [
                {"key": "trade.id", "value": {"stringValue": event.trade_id}},
                {"key": "event.seq", "value": {"intValue": str(event.seq)}},
                {"key": "event.type", "value": {"stringValue": event.event_type}},
                {"key": "actor.role", "value": {"stringValue": event.actor.role.value}},
                {"key": "actor.did", "value": {"stringValue": str(event.actor.did)}},
                {"key": "event.hash", "value": {"stringValue": event.hash}},
                {"key": "command.id", "value": {"stringValue": event.command_id}},
            ],
            "status": {
                "code": _STATUS_ERROR if failed else _STATUS_OK,
                "message": event.event_type if failed else "",
            },
        }

    def export(self, events: Sequence[TradeEvent]) -> dict[str, Any]:
        """Return the OTLP request as a JSON-ready dict."""
        spans = [self.span(event) for event in events]
        return {
            "resourceSpans": [
                {
                    "resource": self.resource(),
                    "scopeSpans": [
                        {
                            "scope": {"name": "agent-deal.state-machine", "version": "0.2.0"},
                            "spans": spans,
                        }
                    ],
                }
            ]
        }
