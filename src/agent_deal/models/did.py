"""W3C Decentralized Identifiers: the ``did:key`` and ``did:web`` subset.

agent-deal does not resolve DID documents (that needs a network + a driver);
it validates the identifier syntax strictly and treats the DID string as the
stable identity key.  Two methods are supported:

- ``did:key``  — a multibase(base58btc) multikey.  We decode it and require an
  Ed25519 public key (multicodec ``0xed01``) so a typo or an unsupported key
  type is rejected, not silently accepted.
- ``did:web``  — a lowercase domain plus optional path segments, used for
  HTTPS-resolvable identities.

Anything else raises :class:`DIDError`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["DID", "DIDError", "multibase_ed25519"]

_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_INDEX = {char: index for index, char in enumerate(_B58_ALPHABET)}

_DID_KEY_BODY = re.compile(r"^z([1-9A-HJ-NP-Za-km-z]+)$")
_DID_WEB_DOMAIN = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_DID_WEB_SEGMENT = re.compile(r"^[A-Za-z0-9._%-]+$")

#: ``ed25519-pub`` multicodec prefix, big-endian (0xed 0x01).
_ED25519_PREFIX = b"\xed\x01"
_ED25519_KEY_BYTES = 32
_MAX_DID_LENGTH = 256


class DIDError(ValueError):
    """The string is not a DID agent-deal accepts."""


def _base58_decode(text: str) -> bytes:
    number = 0
    for char in text:
        index = _B58_INDEX.get(char)
        if index is None:
            raise DIDError(f"invalid base58 character {char!r}")
        number = number * 58 + index
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    # Every leading '1' is a leading zero byte.
    padding = len(text) - len(text.lstrip("1"))
    return b"\x00" * padding + body


def _base58_encode(data: bytes) -> str:
    number = int.from_bytes(data, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = _B58_ALPHABET[remainder] + encoded
    padding = len(data) - len(data.lstrip(b"\x00"))
    return "1" * padding + encoded


@dataclass(frozen=True, slots=True)
class DID:
    """A validated DID string, split into ``method`` and ``method_specific``."""

    method: str
    method_specific: str

    def __str__(self) -> str:
        return f"did:{self.method}:{self.method_specific}"

    @classmethod
    def parse(cls, raw: object) -> DID:
        """Parse and strictly validate a DID string."""
        if not isinstance(raw, str):
            raise DIDError(f"DID must be a string, got {type(raw).__name__}")
        if not raw or len(raw) > _MAX_DID_LENGTH:
            raise DIDError(f"DID length must be 1..{_MAX_DID_LENGTH}")
        if raw != raw.strip():
            raise DIDError("DID must not have surrounding whitespace")
        parts = raw.split(":", 2)
        if len(parts) != 3 or parts[0] != "did":
            raise DIDError(f"not a DID: {raw!r}")
        _, method, body = parts
        if method == "key":
            return cls._parse_key(body)
        if method == "web":
            return cls._parse_web(body)
        raise DIDError(f"unsupported DID method {method!r} (use did:key or did:web)")

    @classmethod
    def _parse_key(cls, body: str) -> DID:
        match = _DID_KEY_BODY.match(body)
        if match is None:
            raise DIDError("did:key must be a base58btc multibase string (prefix 'z')")
        decoded = _base58_decode(match.group(1))
        if len(decoded) != 2 + _ED25519_KEY_BYTES or not decoded.startswith(_ED25519_PREFIX):
            raise DIDError("did:key must encode an Ed25519 public key (multicodec 0xed01)")
        return cls("key", body)

    @classmethod
    def _parse_web(cls, body: str) -> DID:
        domain, *segments = body.split(":")
        if _DID_WEB_DOMAIN.match(domain) is None:
            raise DIDError(f"did:web domain must be lowercase and dotted: {domain!r}")
        for segment in segments:
            if segment in ("", ".", "..") or _DID_WEB_SEGMENT.match(segment) is None:
                raise DIDError(f"invalid did:web path segment {segment!r}")
        return cls("web", body)

    # -- construction helpers ---------------------------------------------

    @classmethod
    def from_key(cls, public_key: bytes) -> DID:
        """Build a ``did:key`` from raw 32-byte Ed25519 material."""
        if len(public_key) != _ED25519_KEY_BYTES:
            raise DIDError("Ed25519 public key must be 32 bytes")
        return cls.parse("did:key:z" + _base58_encode(_ED25519_PREFIX + public_key))

    def is_key(self) -> bool:
        return self.method == "key"

    def is_web(self) -> bool:
        return self.method == "web"

    def public_key_bytes(self) -> bytes:
        """The Ed25519 public key carried by a ``did:key`` (multicodec stripped)."""
        if self.method != "key":
            raise DIDError("only did:key carries a public key inline")
        decoded = _base58_decode(self.method_specific[1:])
        if len(decoded) != 2 + _ED25519_KEY_BYTES or not decoded.startswith(_ED25519_PREFIX):
            raise DIDError("did:key must encode an Ed25519 public key")
        return decoded[2:]

    def verify(self, message: bytes, signature: bytes) -> bool:
        """Verify an Ed25519 signature against this DID's public key."""
        from agent_deal.crypto.ed25519 import verify as verify_ed25519

        return verify_ed25519(self.public_key_bytes(), message, signature)


def multibase_ed25519(public_key: bytes) -> str:
    """Encode a raw Ed25519 public key as ``z`` + base58btc(multicodec + key)."""
    if len(public_key) != _ED25519_KEY_BYTES:
        raise DIDError("Ed25519 public key must be 32 bytes")
    return "z" + _base58_encode(_ED25519_PREFIX + public_key)
