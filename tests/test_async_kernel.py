"""T-ASYNC: the asyncio micro-kernel and its concurrency guarantees."""

from __future__ import annotations

import asyncio

from agent_deal import AgentDealError, PolicyRef, TradeStatus, TradeView
from agent_deal.async_kernel import AsyncTradeNode
from tests.factories import BUYER, NOW, SELLER, TRADE_ID, make_terms
from tests.test_engine import make_delivery, make_engine

_TERMS = make_terms(required_evidence_kinds=(), delivery_deadline=NOW)


def test_100_concurrent_funds_are_serialised(tmp_path) -> None:
    engine, store, *_rest = make_engine(tmp_path)
    node = AsyncTradeNode(engine)

    async def scenario() -> list[object]:
        await node.propose(
            trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS, command_id="p"
        )
        return await asyncio.gather(
            *[
                node.fund(trade_id=TRADE_ID, actor=BUYER, command_id=f"c{index}")
                for index in range(100)
            ],
            return_exceptions=True,
        )

    results = asyncio.run(scenario())

    successes = [item for item in results if isinstance(item, TradeView)]
    rejections = [item for item in results if isinstance(item, AgentDealError)]
    assert len(successes) == 1
    assert len(rejections) == 99
    assert all(isinstance(item, AgentDealError) for item in rejections)

    events = store.load_events(TRADE_ID)
    assert [event.seq for event in events] == [1, 2]  # no lost or duplicated append
    assert store.replay(TRADE_ID).status is TradeStatus.ESCROWED


def test_async_happy_path(tmp_path) -> None:
    engine, store, *_rest = make_engine(tmp_path)
    node = AsyncTradeNode(engine)
    terms = make_terms(required_evidence_kinds=(),
                       verification_policy=PolicyRef("always.pass", "1.0.0"))

    async def scenario() -> TradeView:
        await node.propose(
            trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="p"
        )
        await node.fund(trade_id=TRADE_ID, actor=BUYER, command_id="f")
        await node.deliver(
            trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="d"
        )
        return await node.verify(trade_id=TRADE_ID, actor=BUYER, command_id="v")

    view = asyncio.run(scenario())
    assert view.status is TradeStatus.VERIFIED
    assert [event.seq for event in store.load_events(TRADE_ID)] == [1, 2, 3, 4]


def test_async_tick(tmp_path) -> None:
    from datetime import timedelta

    engine, store, ledger, evidence, registry, clock, ids = make_engine(tmp_path)
    node = AsyncTradeNode(engine)
    terms = make_terms(required_evidence_kinds=(), delivery_deadline=NOW + timedelta(hours=1))

    async def scenario() -> list:
        await node.propose(
            trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="p"
        )
        await node.fund(trade_id=TRADE_ID, actor=BUYER, command_id="f")
        clock.advance(timedelta(hours=2))
        return await node.tick()

    results = asyncio.run(scenario())
    assert len(results) == 1
    assert store.replay(TRADE_ID).status is TradeStatus.CANCELLED


def test_async_node_exposes_reads(tmp_path) -> None:
    engine, _store, *_rest = make_engine(tmp_path)
    node = AsyncTradeNode(engine)

    async def scenario() -> None:
        await node.propose(
            trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS, command_id="p"
        )

    asyncio.run(scenario())
    assert node.replay(TRADE_ID).status is TradeStatus.PROPOSED
    assert len(node.events(TRADE_ID)) == 1
    assert node.engine is engine


def test_async_full_lifecycle(tmp_path) -> None:
    from agent_deal import PolicyRef

    engine, store, ledger, evidence_store, registry, clock, ids = make_engine(tmp_path)
    node = AsyncTradeNode(engine)
    terms = make_terms(required_evidence_kinds=(),
                       verification_policy=PolicyRef("tests.report", "1.0.0"))

    async def scenario() -> TradeView:
        await node.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms,
            command_id="p")
        await node.fund(trade_id=TRADE_ID, actor=BUYER, command_id="f")
        await node.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(),
            command_id="d")
        await node.attach_evidence(trade_id=TRADE_ID, actor=BUYER,
                                   data=b'{"failures":0,"total":5}', kind="test_report",
                                   command_id="e")
        await node.verify(trade_id=TRADE_ID, actor=BUYER, command_id="v")
        return await node.settle(trade_id=TRADE_ID, actor=BUYER, command_id="s")

    assert asyncio.run(scenario()).status is TradeStatus.SETTLED


def test_async_dispute_and_arbitrate(tmp_path) -> None:
    from tests.factories import ARBITER

    engine, store, *_rest = make_engine(tmp_path)
    node = AsyncTradeNode(engine)
    terms = make_terms(required_evidence_kinds=(),
                       arbitration_policy=__import__("agent_deal").PolicyRef("fixed.refund",
                           "1.0.0"))

    async def scenario() -> TradeView:
        await node.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms,
            command_id="p")
        await node.fund(trade_id=TRADE_ID, actor=BUYER, command_id="f")
        await node.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(),
            command_id="d")
        await node.dispute(trade_id=TRADE_ID, actor=BUYER, reason_code="x", claim="y",
            command_id="dsp")
        return await node.arbitrate(trade_id=TRADE_ID, actor=ARBITER, command_id="a")

    assert asyncio.run(scenario()).status is TradeStatus.REFUNDED


def test_async_cancel(tmp_path) -> None:
    engine, store, *_rest = make_engine(tmp_path)
    node = AsyncTradeNode(engine)

    async def scenario() -> TradeView:
        await node.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_TERMS,
            command_id="p")
        await node.fund(trade_id=TRADE_ID, actor=BUYER, command_id="f")
        return await node.cancel(trade_id=TRADE_ID, actor=BUYER, reason="stop", command_id="c")

    assert asyncio.run(scenario()).status is TradeStatus.CANCELLED
