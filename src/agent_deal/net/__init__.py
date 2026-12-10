"""P2P networking: authenticated gossip and signed tree heads."""

from __future__ import annotations

from agent_deal.net.gossip import GossipError, GossipNode, PeerConnection, decode_node, encode_node
from agent_deal.net.identity import NodeIdentity, PeerTrustStore
from agent_deal.net.message import (
    MessageError,
    ReplayGuard,
    SignedMessage,
    sign_message,
    verify_message,
)
from agent_deal.net.sth import (
    SignedTreeHead,
    STHError,
    TransparencyGossip,
    sign_tree_head,
)

__all__ = [
    "GossipError",
    "GossipNode",
    "MessageError",
    "NodeIdentity",
    "PeerConnection",
    "PeerTrustStore",
    "ReplayGuard",
    "STHError",
    "SignedMessage",
    "SignedTreeHead",
    "TransparencyGossip",
    "decode_node",
    "encode_node",
    "sign_message",
    "sign_tree_head",
    "verify_message",
]
