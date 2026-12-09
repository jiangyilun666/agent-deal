"""T-WATCH: runtime enforcement via the daemon watcher."""

from __future__ import annotations

import time
from datetime import timedelta

import pytest

from agent_deal import TradeStatus
from agent_deal.watcher import Watcher
from tests.factories import BUYER, NOW, SELLER, TRADE_ID, make_terms
from tests.test_engine import make_engine


class _StubEngine:
    def __init__(self, calls: list[int]) -> None:
        self._calls = calls

    def tick(self) -> list:
        self._calls.append(1)
        return []


class _BoomEngine:
    def tick(self) -> list:
        raise RuntimeError("boom")


def test_run_once_enforces_delivery_timeout(tmp_path) -> None:
    engine, store, _ledger, _evidence, _registry, clock, _ids = make_engine(tmp_path)
    terms = make_terms(required_evidence_kinds=(), delivery_deadline=NOW + timedelta(hours=1))
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="c1")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="c2")

    clock.advance(timedelta(hours=2))
    watcher = Watcher(lambda: engine, interval_seconds=0.5)
    results = watcher.run_once()

    assert len(results) == 1
    assert results[0].deadline_kind == "delivery"
    assert store.replay(TRADE_ID).status is TradeStatus.CANCELLED
    assert watcher.cycles == 1


def test_watcher_thread_ticks_and_stops() -> None:
    calls: list[int] = []
    watcher = Watcher(lambda: _StubEngine(calls), interval_seconds=0.01)
    assert watcher.running is False
    watcher.start()
    time.sleep(0.05)
    watcher.stop()
    assert watcher.running is False
    assert len(calls) >= 1


def test_watcher_survives_engine_errors() -> None:
    seen: list[BaseException] = []
    watcher = Watcher(lambda: _BoomEngine(), interval_seconds=0.01, on_error=seen.append)
    watcher.start()
    time.sleep(0.05)
    watcher.stop()
    assert seen
    assert isinstance(watcher.last_error, RuntimeError)


def test_watcher_rejects_bad_interval() -> None:
    with pytest.raises(ValueError):
        Watcher(lambda: _StubEngine([]), interval_seconds=0)


def test_watcher_rejects_non_callable() -> None:
    with pytest.raises(TypeError):
        Watcher("not callable")  # type: ignore[arg-type]


def test_watcher_context_manager() -> None:
    calls: list[int] = []
    with Watcher(lambda: _StubEngine(calls), interval_seconds=0.01) as watcher:
        time.sleep(0.03)
    assert watcher.running is False


def test_watcher_interval_property() -> None:
    assert Watcher(lambda: _StubEngine([]), interval_seconds=2.5).interval_seconds == 2.5


def test_watcher_double_start_is_a_noop() -> None:
    calls: list[int] = []
    watcher = Watcher(lambda: _StubEngine(calls), interval_seconds=0.01)
    watcher.start()
    watcher.start()
    time.sleep(0.03)
    watcher.stop()


def test_watcher_stop_before_start() -> None:
    Watcher(lambda: _StubEngine([]), interval_seconds=0.01).stop()


def test_watcher_survives_errors_without_callback() -> None:
    watcher = Watcher(lambda: _BoomEngine(), interval_seconds=0.01)
    watcher.start()
    time.sleep(0.03)
    watcher.stop()
    assert isinstance(watcher.last_error, RuntimeError)
