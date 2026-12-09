"""T-FUZZ: Hypothesis drives random command sequences through the engine.

Properties that must hold for *any* input:

- the engine raises only :class:`AgentDealError` subclasses — never a bare
  ``TypeError``/``KeyError``/``AttributeError`` from deep inside a handler;
- money never goes negative and escrow never over-releases
  (``released + refunded <= reserved``);
- a terminal trade never changes status, whatever command is thrown at it.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from agent_deal import AgentDealError, ArtifactRef, Delivery, TradeStatus
from agent_deal.hashing import GENESIS_PREV_HASH
from agent_deal.machine.replay import replay
from tests.factories import (
    ARBITER,
    BUYER,
    NOW,
    SELLER,
    TRADE_ID,
    happy_path_steps,
    make_event,
    make_terms,
)
from tests.test_engine import make_engine

_COMMANDS = ("fund", "deliver", "verify", "dispute", "arbitrate", "settle", "cancel", "tick")

_SETTINGS = settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)


@contextmanager
def _fresh_engine() -> Iterator[tuple]:
    tmp = Path(tempfile.mkdtemp(prefix="agent-deal-fuzz-"))
    store = None
    try:
        engine, store, ledger, *_ = make_engine(tmp)
        yield engine, store, ledger
    finally:
        if store is not None:
            store.close()
        shutil.rmtree(tmp, ignore_errors=True)


def _ok_delivery() -> Delivery:
    return Delivery(
        delivery_id="dly_fuzz",
        summary="fuzz delivery",
        artifacts=(ArtifactRef("src/fuzz.py", "a" * 64, 1),),
        manifest_sha256="b" * 64,
        evidence_refs=(),
        submitted_at=NOW,
    )


def _terms():
    return make_terms(required_evidence_kinds=(), delivery_deadline=NOW)


def _dispatch(engine, kind: str, command_id: str) -> None:
    if kind == "fund":
        engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id=command_id)
    elif kind == "deliver":
        engine.deliver(
            trade_id=TRADE_ID, actor=SELLER, delivery=_ok_delivery(),
            command_id=command_id,
        )
    elif kind == "verify":
        engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id=command_id)
    elif kind == "dispute":
        engine.dispute(
            trade_id=TRADE_ID, actor=BUYER, reason_code="fuzz", claim="fuzz", command_id=command_id
        )
    elif kind == "arbitrate":
        engine.arbitrate(trade_id=TRADE_ID, actor=ARBITER, command_id=command_id)
    elif kind == "settle":
        engine.settle(trade_id=TRADE_ID, actor=BUYER, command_id=command_id)
    elif kind == "cancel":
        engine.cancel(trade_id=TRADE_ID, actor=BUYER, reason="fuzz", command_id=command_id)
    elif kind == "tick":
        engine.tick()
    else:  # pragma: no cover - the strategy is a closed set
        raise AssertionError(kind)


def _assert_money(view) -> None:
    assert view.reserved_minor >= 0
    assert view.released_minor >= 0
    assert view.refunded_minor >= 0
    assert view.released_minor + view.refunded_minor <= view.reserved_minor


@given(sequence=st.lists(st.sampled_from(_COMMANDS), min_size=1, max_size=12))
@_SETTINGS
def test_engine_fuzz_never_crashes_or_goes_negative(sequence: list[str]) -> None:
    with _fresh_engine() as (engine, store, ledger):
        engine.propose(
            trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_terms(), command_id="p"
        )
        for index, kind in enumerate(sequence):
            before = store.replay(TRADE_ID)
            try:
                _dispatch(engine, kind, f"c{index}")
            except AgentDealError:
                pass  # a legal refusal is fine; a bare crash is not
            after = store.replay(TRADE_ID)
            if before.status.is_terminal:
                assert after.status is before.status, (
                    f"terminal {before.status} changed to {after.status} after {kind}"
                )
            _assert_money(after)
            ledger.reconcile(TRADE_ID, after)  # must not raise


@given(sequence=st.lists(st.sampled_from(_COMMANDS), min_size=1, max_size=8))
@_SETTINGS
def test_arbitration_never_overdraws(sequence: list[str]) -> None:
    with _fresh_engine() as (engine, store, _ledger):
        engine.propose(
            trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=_terms(), command_id="p"
        )
        engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="f")
        engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=_ok_delivery(), command_id="d")
        for index, kind in enumerate(sequence):
            try:
                _dispatch(engine, kind, f"x{index}")
            except AgentDealError:
                pass
            _assert_money(store.replay(TRADE_ID))


def _happy_events() -> list:
    events = []
    prev_hash = GENESIS_PREV_HASH
    for index, (payload, actor) in enumerate(happy_path_steps(), start=1):
        event = make_event(seq=index, payload=payload, actor=actor, prev_hash=prev_hash)
        events.append(event)
        prev_hash = event.hash
    return events


@given(order=st.lists(st.integers(min_value=0, max_value=5), min_size=1, max_size=10))
@_SETTINGS
def test_replay_fuzz_never_crashes(order: list[int]) -> None:
    events = _happy_events()
    selected = [events[index % len(events)] for index in order]
    try:
        view = replay(selected)
    except AgentDealError:
        return
    assert isinstance(view.status, TradeStatus)
