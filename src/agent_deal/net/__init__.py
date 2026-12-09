"""P2P networking: authenticated gossip, signed tree heads, BFT confirmation."""

from __future__ import annotations

from agent_deal.net.consensus import (
    CRITICAL_EVENT_TYPES,
    BFTConfirmation,
    BFTGate,
    ConsensusEngine,
    ConsensusError,
    TransactionProposal,
    VoteSignature,
    is_critical,
)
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
    "BFTConfirmation",
    "BFTGate",
    "CRITICAL_EVENT_TYPES",
    "ConsensusEngine",
    "ConsensusError",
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
    "TransactionProposal",
    "TransparencyGossip",
    "VoteSignature",
    "decode_node",
    "encode_node",
    "is_critical",
    "sign_message",
    "sign_tree_head",
    "verify_message",
]
