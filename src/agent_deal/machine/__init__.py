"""The state machine: transition table, guards, pure replay."""

from __future__ import annotations

from agent_deal.machine.guards import GUARD_NAMES, GUARDS, run_guards
from agent_deal.machine.replay import replay, replay_snapshots
from agent_deal.machine.transitions import FACT_EVENTS, TRANSITIONS, Transition, is_allowed, resolve

__all__ = [
    "FACT_EVENTS",
    "GUARDS",
    "GUARD_NAMES",
    "TRANSITIONS",
    "Transition",
    "is_allowed",
    "replay",
    "replay_snapshots",
    "resolve",
    "run_guards",
]
