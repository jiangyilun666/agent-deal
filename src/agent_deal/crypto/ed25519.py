"""Pure-Python Ed25519 (RFC 8032): asymmetric signatures without a C extension.

Symmetric HMAC cannot be a public-infrastructure primitive: both parties sharing
a key means either can forge the other's signature.  Ed25519 gives every party a
keypair; only the public half is broadcast (inside a ``did:key``).

The arithmetic is deliberately the straightforward "affine + modular inverse"
form from the RFC 8032 reference rather than a constant-time ref10 port: it is
easy to audit and correct, and this library is not a side-channel-hardened
production signer.  See SECURITY.md for that boundary.
"""

from __future__ import annotations

import hashlib
import os

__all__ = [
    "Ed25519Error",
    "generate_keypair",
    "public_key",
    "sign",
    "verify",
]

P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)

SEED_BYTES = 32
PUBLIC_KEY_BYTES = 32
SIGNATURE_BYTES = 64


class Ed25519Error(ValueError):
    """Malformed seed, public key or signature."""


def _h512(data: bytes) -> bytes:
    return hashlib.sha512(data).digest()


def _inv(value: int) -> int:
    return pow(value, P - 2, P)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * _inv(D * y * y + 1) % P
    x = pow(xx, (P + 3) // 8, P)
    if (x * x - xx) % P != 0:
        x = x * SQRT_M1 % P
    if x % 2 != 0:
        x = P - x
    return x


_BY = 4 * _inv(5) % P
_BX = _xrecover(_BY)
BASE = (_BX % P, _BY % P)

Point = tuple[int, int]


def _edwards(left: Point, right: Point) -> Point:
    x1, y1 = left
    x2, y2 = right
    product = D * x1 * x2 * y1 * y2 % P
    x3 = (x1 * y2 + x2 * y1) * _inv(1 + product) % P
    y3 = (y1 * y2 + x1 * x2) * _inv(1 - product) % P
    return (x3, y3)


def _scalarmult(point: Point, scalar: int) -> Point:
    result: Point = (0, 1)
    addend = point
    while scalar > 0:
        if scalar & 1:
            result = _edwards(result, addend)
        addend = _edwards(addend, addend)
        scalar >>= 1
    return result


def _encode_point(point: Point) -> bytes:
    x, y = point
    return (y | ((x & 1) << 255)).to_bytes(PUBLIC_KEY_BYTES, "little")


def _on_curve(point: Point) -> bool:
    x, y = point
    return (-x * x + y * y - 1 - D * x * x * y * y) % P == 0


def _decode_point(data: bytes) -> Point:
    if len(data) != PUBLIC_KEY_BYTES:
        raise Ed25519Error("point must be 32 bytes")
    value = int.from_bytes(data, "little")
    y = value & ((1 << 255) - 1)
    if y >= P:
        raise Ed25519Error("point y coordinate out of range")
    x = _xrecover(y)
    if (x & 1) != (value >> 255):
        x = P - x
    point = (x % P, y)
    if not _on_curve(point):
        raise Ed25519Error("point is not on the curve")
    return point


def _clamp(digest: bytes) -> int:
    raw = bytearray(digest[:SEED_BYTES])
    raw[0] &= 248
    raw[31] &= 127
    raw[31] |= 64
    return int.from_bytes(raw, "little")


def _hash_to_scalar(data: bytes) -> int:
    return int.from_bytes(_h512(data), "little") % L


def public_key(seed: bytes) -> bytes:
    """Derive the 32-byte public key from a 32-byte private seed."""
    if len(seed) != SEED_BYTES:
        raise Ed25519Error(f"seed must be {SEED_BYTES} bytes")
    return _encode_point(_scalarmult(BASE, _clamp(_h512(seed))))


def sign(seed: bytes, message: bytes) -> bytes:
    """Return the 64-byte RFC 8032 signature of ``message``."""
    if len(seed) != SEED_BYTES:
        raise Ed25519Error(f"seed must be {SEED_BYTES} bytes")
    digest = _h512(seed)
    scalar = _clamp(digest)
    prefix = digest[SEED_BYTES:]
    pk = _encode_point(_scalarmult(BASE, scalar))
    nonce = _hash_to_scalar(prefix + message)
    encoded_r = _encode_point(_scalarmult(BASE, nonce))
    challenge = _hash_to_scalar(encoded_r + pk + message)
    s = (nonce + challenge * scalar) % L
    return encoded_r + s.to_bytes(32, "little")


def verify(public: bytes, message: bytes, signature: bytes) -> bool:
    """Return True iff ``signature`` is valid for ``message`` under ``public``."""
    if len(public) != PUBLIC_KEY_BYTES or len(signature) != SIGNATURE_BYTES:
        return False
    try:
        public_point = _decode_point(public)
        r_point = _decode_point(signature[:32])
    except Ed25519Error:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= L:
        return False
    challenge = _hash_to_scalar(signature[:32] + public + message)
    return _scalarmult(BASE, s) == _edwards(r_point, _scalarmult(public_point, challenge))


def generate_keypair(seed: bytes | None = None) -> tuple[bytes, bytes]:
    """Return ``(seed, public_key)``; a random 32-byte seed when omitted."""
    if seed is None:
        seed = os.urandom(SEED_BYTES)
    if len(seed) != SEED_BYTES:
        raise Ed25519Error(f"seed must be {SEED_BYTES} bytes")
    return seed, public_key(seed)
