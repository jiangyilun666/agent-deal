"""Multi-replica state synchronisation."""

from __future__ import annotations

from agent_deal.sync.crdt import CRDTEntry, CRDTEventStore, MergeResult

__all__ = ["CRDTEntry", "CRDTEventStore", "MergeResult"]
