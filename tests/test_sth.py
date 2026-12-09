"""T-STH: signed tree heads and split-view detection."""

from __future__ import annotations

import dataclasses

import pytest

from agent_deal.merkle import MerkleLog
from agent_deal.net import SignedTreeHead, STHError, TransparencyGossip, sign_tree_head

SEED = bytes(range(32))


def _log(*items: str) -> MerkleLog:
    log = MerkleLog()
    for item in items:
        log.append(item)
    return log


def test_sth_signs_and_verifies() -> None:
    head = sign_tree_head("node-a", SEED, _log("a", "b"), timestamp=123)
    assert head.tree_size == 2
    assert head.verifies()
    assert SignedTreeHead.from_dict(head.to_dict()) == head


def test_tampered_sth_is_rejected() -> None:
    head = sign_tree_head("node-a", SEED, _log("a"), timestamp=123)
    forged = dataclasses.replace(head, root_hash="0" * 64)
    assert not forged.verifies()


def test_transparency_gossip_detects_a_split_view() -> None:
    gossip = TransparencyGossip()
    first = sign_tree_head("node-a", SEED, _log("a"), timestamp=1)
    gossip.observe(first)
    assert len(gossip) == 1
    split = sign_tree_head("node-a", SEED, _log("b"), timestamp=1)
    with pytest.raises(STHError):
        gossip.observe(split)


def test_transparency_gossip_requires_quorum() -> None:
    gossip = TransparencyGossip()
    gossip.observe(sign_tree_head("node-a", SEED, _log("a"), timestamp=1))
    with pytest.raises(STHError):
        gossip.agreed_root(minimum_peers=2)
    gossip.observe(sign_tree_head("node-b", bytes(range(1, 33)), _log("a"), timestamp=1))
    assert gossip.agreed_root(minimum_peers=2) == _log("a").root


def test_bad_signature_rejected() -> None:
    head = sign_tree_head("node-a", SEED, _log("a"), timestamp=1)
    forged = dataclasses.replace(head, signature=b"\x00" * 64)
    with pytest.raises(STHError):
        TransparencyGossip().observe(forged)
