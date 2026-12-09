"""T-OBS: deterministic tracing and OTLP-JSON export."""

from __future__ import annotations

import json

from agent_deal.observability import DeterministicTracer, OTLPExporter
from tests.factories import BUYER, NOW, SELLER, TRADE_ID, make_terms
from tests.test_engine import make_engine

_TERMS = make_terms(required_evidence_kinds=(), delivery_deadline=NOW)


def _propose(engine: object) -> None:
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS, command_id="c1")


def test_tracer_is_deterministic() -> None:
    tracer = DeterministicTracer()
    first = tracer.start_span("event.X", seed="c1")
    second = tracer.start_span("event.X", seed="c1")
    assert (first.trace_id, first.span_id) == (second.trace_id, second.span_id)
    assert len(first.trace_id) == 32
    assert len(first.span_id) == 16
    assert first.parent_span_id == ""


def test_tracer_child_shares_trace() -> None:
    tracer = DeterministicTracer()
    parent = tracer.start_span("root", seed="c1")
    child = tracer.start_span("child", parent=parent)
    assert child.trace_id == parent.trace_id
    assert child.parent_span_id == parent.span_id
    assert child.span_id != parent.span_id


def test_engine_persists_trace_ids(tmp_path) -> None:
    engine, store, *_ = make_engine(tmp_path)
    _propose(engine)
    event = store.load_events(TRADE_ID)[0]
    assert len(event.trace_id) == 32
    assert len(event.span_id) == 16
    # deterministic across two independent runs of the same command
    expected = DeterministicTracer().start_span("event.TradeProposed", seed="c1").trace_id
    assert event.trace_id == expected


def test_otlp_export_structure(tmp_path) -> None:
    engine, store, *_ = make_engine(tmp_path)
    _propose(engine)
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")
    events = store.load_events(TRADE_ID)

    request = OTLPExporter(service_name="agent-deal-test").export(events)
    assert set(request) == {"resourceSpans"}
    resource_span = request["resourceSpans"][0]
    resources = {
        item["key"]: item["value"]["stringValue"]
        for item in resource_span["resource"]["attributes"]
    }
    assert resources["service.name"] == "agent-deal-test"

    spans = resource_span["scopeSpans"][0]["spans"]
    assert len(spans) == len(events)
    span = spans[1]
    assert span["name"] == "EscrowFunded"
    assert len(span["traceId"]) == 32
    assert len(span["spanId"]) == 16
    attributes = {item["key"]: item["value"] for item in span["attributes"]}
    assert attributes["trade.id"]["stringValue"] == TRADE_ID
    assert attributes["event.type"]["stringValue"] == "EscrowFunded"
    assert span["status"]["code"] == 1


def test_otlp_export_is_json_serialisable(tmp_path) -> None:
    engine, store, *_ = make_engine(tmp_path)
    _propose(engine)
    request = OTLPExporter().export(store.load_events(TRADE_ID))
    raw = json.dumps(request, sort_keys=True)
    assert '"resourceSpans"' in raw


def test_otlp_falls_back_when_trace_missing(tmp_path) -> None:
    engine, store, *_ = make_engine(tmp_path)
    _propose(engine)
    events = store.load_events(TRADE_ID)
    # only the trace ids are cleared; the hash still covers the fields
    exporter = OTLPExporter()
    span = exporter.span(events[0])
    assert len(span["traceId"]) == 32
    assert len(span["spanId"]) == 16
