"""asyncio micro-kernel over the pure domain core.

``AsyncTradeNode`` is the V3 write surface.  The state machine itself stays a
pure, synchronous function of the event stream (``machine.replay``/``guards``);
what becomes asynchronous is *orchestration*: a per-trade ``asyncio.Lock``
serializes coroutines, and the store's ``expected_version`` check is the
optimistic-concurrency backstop for anything the lock cannot see (another
process, another node).

Keeping the domain core synchronous is deliberate: it is pure CPU work with no
I/O, so wrapping it in ``async`` would add noise without adding concurrency.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any, TypeVar

from agent_deal.engine.engine import TickResult, TradeEngine
from agent_deal.events.envelope import TradeEvent
from agent_deal.models.state import Actor, Delivery, TradeTerms, TradeView
from agent_deal.policies.protocol import ArbitrationDecision

__all__ = ["AsyncTradeNode"]

T = TypeVar("T")


class AsyncTradeNode:
    """An async facade over :class:`TradeEngine` with per-trade serialization."""

    def __init__(self, engine: TradeEngine) -> None:
        self._engine = engine
        self._locks: dict[str, asyncio.Lock] = {}
        self._registry_lock = asyncio.Lock()

    # -- lock management --------------------------------------------------

    async def _lock_for(self, trade_id: str) -> asyncio.Lock:
        async with self._registry_lock:
            lock = self._locks.get(trade_id)
            if lock is None:
                lock = asyncio.Lock()
                self._locks[trade_id] = lock
            return lock

    async def _run(self, trade_id: str, call: Coroutine[Any, Any, T]) -> T:
        lock = await self._lock_for(trade_id)
        async with lock:
            return await call

    @property
    def engine(self) -> TradeEngine:
        return self._engine

    # -- commands ---------------------------------------------------------

    async def propose(
        self, *, trade_id: str, buyer: Actor, seller: Actor, terms: TradeTerms,
        command_id: str | None = None,
    ) -> TradeView:
        lock = await self._lock_for(trade_id)
        async with lock:
            return self._engine.propose(
                trade_id=trade_id, buyer=buyer, seller=seller, terms=terms, command_id=command_id
            )

    async def fund(self, *, trade_id: str, actor: Actor,
        command_id: str | None = None) -> TradeView:
        lock = await self._lock_for(trade_id)
        async with lock:
            return self._engine.fund(trade_id=trade_id, actor=actor, command_id=command_id)

    async def deliver(
        self, *, trade_id: str, actor: Actor, delivery: Delivery, command_id: str | None = None,
    ) -> TradeView:
        lock = await self._lock_for(trade_id)
        async with lock:
            return self._engine.deliver(
                trade_id=trade_id, actor=actor, delivery=delivery, command_id=command_id
            )

    async def attach_evidence(
        self, *, trade_id: str, actor: Actor, data: bytes, kind: str,
        media_type: str | None = None, description: str = "", command_id: str | None = None,
    ) -> TradeView:
        lock = await self._lock_for(trade_id)
        async with lock:
            return self._engine.attach_evidence(
                trade_id=trade_id, actor=actor, data=data, kind=kind, media_type=media_type,
                description=description, command_id=command_id,
            )

    async def verify(self, *, trade_id: str, actor: Actor,
        command_id: str | None = None) -> TradeView:
        lock = await self._lock_for(trade_id)
        async with lock:
            return self._engine.verify(trade_id=trade_id, actor=actor, command_id=command_id)

    async def dispute(
        self, *, trade_id: str, actor: Actor, reason_code: str, claim: str,
        evidence_refs: tuple[str, ...] = (), command_id: str | None = None,
    ) -> TradeView:
        lock = await self._lock_for(trade_id)
        async with lock:
            return self._engine.dispute(
                trade_id=trade_id, actor=actor, reason_code=reason_code, claim=claim,
                evidence_refs=evidence_refs, command_id=command_id,
            )

    async def arbitrate(
        self, *, trade_id: str, actor: Actor, command_id: str | None = None,
        decision: ArbitrationDecision | None = None,
    ) -> TradeView:
        lock = await self._lock_for(trade_id)
        async with lock:
            return self._engine.arbitrate(
                trade_id=trade_id, actor=actor, command_id=command_id, decision=decision,
            )

    async def settle(self, *, trade_id: str, actor: Actor,
        command_id: str | None = None) -> TradeView:
        lock = await self._lock_for(trade_id)
        async with lock:
            return self._engine.settle(trade_id=trade_id, actor=actor, command_id=command_id)

    async def cancel(
        self, *, trade_id: str, actor: Actor, reason: str,
        consent: tuple[str, str] | None = None, command_id: str | None = None,
    ) -> TradeView:
        lock = await self._lock_for(trade_id)
        async with lock:
            return self._engine.cancel(
                trade_id=trade_id, actor=actor, reason=reason, consent=consent,
                command_id=command_id,
            )

    async def tick(self) -> list[TickResult]:
        return self._engine.tick()

    def replay(self, trade_id: str) -> TradeView:
        return self._engine._store.replay(trade_id)  # noqa: SLF001 - read-only facade

    def events(self, trade_id: str) -> list[TradeEvent]:
        return self._engine._store.load_events(trade_id)  # noqa: SLF001 - read-only facade
