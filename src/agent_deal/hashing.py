"""Deterministic hashing primitives.

``event_hash`` is the project's only integrity primitive so far.  It is a
**tamper-evidence** device, not a tamper-*proof* one: whoever can rewrite the
whole SQLite file can also recompute the whole chain.  ``SECURITY.md`` says so
explicitly, and this module must not be described more strongly than that.

Hash layout (fixed by DESIGN.md):

    sha256("agent-deal/event/v1" ‖ prev_hash ‖ canonical_json(envelope))

``prev_hash`` is a fixed-width 64-character lowercase hex digest, so the
concatenation after the domain tag is unambiguous without an extra separator,
and the genesis event uses 64 zeroes.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any

from .canonical import canonical_json
from .errors import HashingError

__all__ = [
    "EVENT_HASH_DOMAIN",
    "GENESIS_PREV_HASH",
    "event_hash",
    "is_hex_digest",
    "sha256_hex",
]

#: Domain separation tag; changing it invalidates every stored chain, so it is
#: versioned in the name.
EVENT_HASH_DOMAIN = b"agent-deal/event/v1"

#: ``prev_hash`` of the first event of every trade.
GENESIS_PREV_HASH = "0" * 64

_HEX_DIGEST = re.compile(r"\A[0-9a-f]{64}\Z")


def sha256_hex(data: bytes) -> str:
    """Return the lowercase hex sha256 digest of ``data``.

    ``memoryview`` is used so that ``str`` input raises ``TypeError`` instead of
    being silently encoded.
    """
    return hashlib.sha256(memoryview(data)).hexdigest()


def is_hex_digest(value: object) -> bool:
    """True if ``value`` is a 64-character lowercase hex digest."""
    return isinstance(value, str) and _HEX_DIGEST.match(value) is not None


def event_hash(envelope_without_hash: Mapping[str, Any]) -> str:
    """Compute the chained hash of an event envelope.

    Args:
        envelope_without_hash: every field of the event except ``hash`` itself.
            It **must** contain ``prev_hash``.

    Returns:
        64-character lowercase hex digest.

    Raises:
        HashingError: input is not a mapping, or ``prev_hash`` is missing /
            malformed (must be 64 lowercase hex characters).
        CanonicalizationError: the envelope contains a value canonical JSON
            refuses (float, NaN, non-string key, ...).
    """
    if not isinstance(envelope_without_hash, Mapping):
        raise HashingError(
            "event envelope must be a mapping, got "
            f"{type(envelope_without_hash).__name__}"
        )

    prev_hash = envelope_without_hash.get("prev_hash")
    if not (isinstance(prev_hash, str) and is_hex_digest(prev_hash)):
        raise HashingError(
            "event envelope must carry 'prev_hash' as a 64-character lowercase "
            f"hex digest; got {prev_hash!r}"
        )

    material = (
        EVENT_HASH_DOMAIN
        + prev_hash.encode("ascii")
        + canonical_json(dict(envelope_without_hash))
    )
    return sha256_hex(material)
