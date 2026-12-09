"""Runtime enforcement: a daemon that ticks due deadlines on a schedule.

The watcher closes the loop that a pure request/response CLI leaves open: a trade
that nobody touches would otherwise sit in ``ESCROWED``/``DELIVERED`` forever.

Design notes:

- One watcher == one daemon thread.  It calls ``engine.tick()`` every
  ``interval_seconds``; ``tick`` already scans non-terminal trades, compares the
  *current* clock against each deadline and synthesises the matching command.
- SQLite connections are not shareable across threads, so the watcher takes an
  ``engine_factory`` and asks for a **fresh** engine (with its own connection)
  on every cycle.  Passing a single engine from the main thread would be a race.
- A background daemon must never die on a transient error: failures go to
  ``on_error`` (and ``last_error``) instead of killing the thread.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from agent_deal.engine.engine import TickResult, TradeEngine

__all__ = ["Watcher"]


class Watcher:
    """Poll ``engine.tick()`` on a daemon thread until asked to stop."""

    def __init__(
        self,
        engine_factory: Callable[[], TradeEngine],
        interval_seconds: float = 1.0,
        *,
        on_error: Callable[[BaseException], None] | None = None,
    ) -> None:
        if not callable(engine_factory):
            raise TypeError("engine_factory must be callable")
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        self._engine_factory = engine_factory
        self._interval = float(interval_seconds)
        self._on_error = on_error
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._cycles = 0
        self.last_error: BaseException | None = None

    @property
    def interval_seconds(self) -> float:
        return self._interval

    @property
    def cycles(self) -> int:
        return self._cycles

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def run_once(self) -> list[TickResult]:
        """Run a single detection + enforcement pass (synchronous, deterministic)."""
        result = self._engine_factory().tick()
        self._cycles += 1
        return result

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="agent-deal-watcher", daemon=True
            )
            self._thread.start()

    def stop(self, timeout: float | None = 5.0) -> None:
        with self._lock:
            self._stop.set()
            thread = self._thread
            self._thread = None
        if thread is not None:
            thread.join(timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except BaseException as exc:  # noqa: BLE001 - a daemon must survive
                self.last_error = exc
                if self._on_error is not None:
                    self._on_error(exc)
            self._stop.wait(self._interval)

    def __enter__(self) -> Watcher:
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.stop()
