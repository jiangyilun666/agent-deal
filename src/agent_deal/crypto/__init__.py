"""Cryptography primitives (stdlib only)."""

from __future__ import annotations

from agent_deal.crypto.ed25519 import (
    Ed25519Error,
    generate_keypair,
    public_key,
    sign,
    verify,
)

__all__ = ["Ed25519Error", "generate_keypair", "public_key", "sign", "verify"]
