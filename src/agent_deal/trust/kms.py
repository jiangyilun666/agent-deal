"""Standards-shaped KMS adapters (AWS KMS / GCP KMS semantics), stdlib only.

The interface is the cloud KMS call surface, not a local key store:
``create_key`` / ``describe_key`` / ``sign`` / ``verify`` with JSON-shaped
requests and responses and typed error codes.

Crypto note: AWS KMS does not offer Ed25519, and this repository has a pure
Python Ed25519 implementation, so the two shipped mocks speak the *AWS/GCP
request and response shapes* while signing with Ed25519 under the custom
``ED25519_SHA_512`` spec (documented as an extension).  Swapping in a real KMS
means implementing :class:`KeyProvider` against its wire protocol; the call
sites do not change.
"""

from __future__ import annotations

import base64
import enum
from abc import ABC, abstractmethod

from agent_deal.crypto.ed25519 import generate_keypair, sign, verify

__all__ = [
    "KeyProvider",
    "KMSInvalidSignature",
    "KMSNotFoundError",
    "KMSValidationError",
    "MessageType",
    "MockAWSKMS",
    "MockGCPKMS",
    "SigningAlgorithmSpec",
]


class SigningAlgorithmSpec(enum.StrEnum):
    """AWS KMS signing algorithm specs, plus the Ed25519 extension."""

    RSASSA_PKCS1_V1_5_SHA_256 = "RSASSA_PKCS1_V1_5_SHA_256"
    RSASSA_PSS_SHA_256 = "RSASSA_PSS_SHA_256"
    ECDSA_SHA_256 = "ECDSA_SHA_256"
    ECDSA_SHA_384 = "ECDSA_SHA_384"
    ECDSA_SHA_512 = "ECDSA_SHA_512"
    ED25519_SHA_512 = "ED25519_SHA_512"  # extension: not an AWS value


class MessageType(enum.StrEnum):
    """AWS KMS ``MessageType``: sign the message, or a precomputed digest."""

    RAW = "RAW"
    DIGEST = "DIGEST"


class KMSNotFoundError(Exception):
    code = "NotFoundException"


class KMSInvalidKeyUsageError(Exception):
    code = "InvalidKeyUsageException"


class KMSValidationError(Exception):
    code = "ValidationException"


class KMSInvalidSignature(Exception):
    code = "KMSInvalidSignature"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(value: str) -> bytes:
    try:
        return base64.b64decode(value, validate=True)
    except Exception as exc:  # noqa: BLE001 - any decode failure is a validation error
        raise KMSValidationError("value is not valid base64") from exc


class KeyProvider(ABC):
    """The cloud KMS surface: create, describe, sign, verify."""

    @abstractmethod
    def create_key(self, key_id: str, **options: object) -> dict:
        ...

    @abstractmethod
    def describe_key(self, key_id: str) -> dict:
        ...

    @abstractmethod
    def sign(self, request: dict) -> dict:
        ...

    @abstractmethod
    def verify(self, request: dict) -> bool:
        ...

    @abstractmethod
    def public_key(self, key_id: str) -> bytes:
        ...


class _Ed25519Keys:
    """Shared seed management for the two mocks."""

    def __init__(self) -> None:
        self._keys: dict[str, dict[str, object]] = {}

    def add(self, key_id: str, *, hardware_backed: bool) -> dict:
        seed, public = generate_keypair()
        metadata = {
            "key_id": key_id,
            "seed": seed,
            "public_key": public,
            "enabled": True,
            "hardware_backed": hardware_backed,
            "version": 1,
        }
        self._keys[key_id] = metadata
        return metadata

    def get(self, key_id: str) -> dict:
        metadata = self._keys.get(key_id)
        if metadata is None:
            raise KMSNotFoundError(f"key {key_id!r} does not exist")
        if not metadata["enabled"]:
            raise KMSInvalidKeyUsageError(f"key {key_id!r} is disabled")
        return metadata

    def sign(self, key_id: str, payload: bytes) -> bytes:
        return sign(self.get(key_id)["seed"], payload)

    def verify(self, key_id: str, payload: bytes, signature: bytes) -> bool:
        return verify(self.get(key_id)["public_key"], payload, signature)


class MockAWSKMS(KeyProvider):
    """AWS KMS request/response shapes over the Ed25519 extension."""

    def __init__(self) -> None:
        self._keys = _Ed25519Keys()

    def create_key(self, key_id: str, **options: object) -> dict:
        if not isinstance(key_id, str) or not key_id:
            raise KMSValidationError("KeyId must be a non-empty string")
        if key_id in self._keys._keys:  # noqa: SLF001 - internal registry
            raise KMSValidationError(f"key {key_id!r} already exists")
        metadata = self._keys.add(key_id, hardware_backed=True)
        return {
            "KeyMetadata": {
                "KeyId": key_id,
                "KeyUsage": "SIGN_VERIFY",
                "KeySpec": "ED25519",
                "SigningAlgorithms": [SigningAlgorithmSpec.ED25519_SHA_512.value],
                "Enabled": True,
                "KeyManager": "CUSTOMER",
                "KeyState": "Enabled",
                "Origin": "AWS_KMS",
                "CreationDate": metadata["version"],
            }
        }

    def describe_key(self, key_id: str) -> dict:
        self._keys.get(key_id)
        return {
            "KeyMetadata": {
                "KeyId": key_id,
                "KeyUsage": "SIGN_VERIFY",
                "KeySpec": "ED25519",
                "SigningAlgorithms": [SigningAlgorithmSpec.ED25519_SHA_512.value],
                "Enabled": True,
                "KeyState": "Enabled",
            }
        }

    def public_key(self, key_id: str) -> bytes:
        return bytes(self._keys.get(key_id)["public_key"])

    def _payload(self, request: dict) -> tuple[bytes, MessageType]:
        algorithm = request.get("SigningAlgorithm", SigningAlgorithmSpec.ED25519_SHA_512.value)
        if algorithm != SigningAlgorithmSpec.ED25519_SHA_512.value:
            raise KMSInvalidKeyUsageError(f"algorithm {algorithm!r} is not enabled for this key")
        try:
            message_type = MessageType(request.get("MessageType", "RAW"))
        except ValueError as exc:
            raise KMSValidationError("MessageType must be RAW or DIGEST") from exc
        if "Message" not in request:
            raise KMSValidationError("Message is required")
        return _unb64(request["Message"]), message_type

    def sign(self, request: dict) -> dict:
        key_id = request.get("KeyId")
        if not isinstance(key_id, str):
            raise KMSValidationError("KeyId is required")
        payload, _message_type = self._payload(request)
        signature = self._keys.sign(key_id, payload)
        return {
            "KeyId": key_id,
            "Signature": _b64(signature),
            "SigningAlgorithm": SigningAlgorithmSpec.ED25519_SHA_512.value,
        }

    def verify(self, request: dict) -> bool:
        key_id = request.get("KeyId")
        if not isinstance(key_id, str):
            raise KMSValidationError("KeyId is required")
        payload, _message_type = self._payload(request)
        if "Signature" not in request:
            raise KMSValidationError("Signature is required")
        return self._keys.verify(key_id, payload, _unb64(request["Signature"]))


class MockGCPKMS(KeyProvider):
    """GCP Cloud KMS request/response shapes over the Ed25519 extension."""

    def __init__(self) -> None:
        self._keys = _Ed25519Keys()

    def create_key(self, key_id: str, **options: object) -> dict:
        if not isinstance(key_id, str) or not key_id:
            raise KMSValidationError("key name is required")
        self._keys.add(key_id, hardware_backed=True)
        return {
            "name": key_id,
            "purpose": "ASYMMETRIC_SIGN",
            "algorithm": "EC_SIGN_ED25519",
            "state": "ENABLED",
        }

    def describe_key(self, key_id: str) -> dict:
        self._keys.get(key_id)
        return {
            "name": key_id,
            "purpose": "ASYMMETRIC_SIGN",
            "algorithm": "EC_SIGN_ED25519",
            "state": "ENABLED",
        }

    def public_key(self, key_id: str) -> bytes:
        return bytes(self._keys.get(key_id)["public_key"])

    def sign(self, request: dict) -> dict:
        name = request.get("name")
        if not isinstance(name, str):
            raise KMSValidationError("name is required")
        digest = request.get("digest")
        if not isinstance(digest, dict) or "sha256" not in digest:
            raise KMSValidationError("digest.sha256 is required")
        payload = _unb64(digest["sha256"])
        return {"name": name, "signature": _b64(self._keys.sign(name, payload))}

    def verify(self, request: dict) -> bool:
        name = request.get("name")
        if not isinstance(name, str):
            raise KMSValidationError("name is required")
        digest = request.get("digest")
        if not isinstance(digest, dict) or "sha256" not in digest:
            raise KMSValidationError("digest.sha256 is required")
        if "signature" not in request:
            raise KMSValidationError("signature is required")
        return self._keys.verify(name, _unb64(digest["sha256"]), _unb64(request["signature"]))



class RevocationList:
    """A minimal key-revocation list (CRL).

    Each revocation records the instant the key stopped being valid; a verifier
    checks a signature against the key that was valid **at the event's
    timestamp**, not the current one.  This is deliberately tiny: a real CRL
    would be signed and distributed, not just held in memory.
    """

    __slots__ = ("_revoked_at",)

    def __init__(self) -> None:
        self._revoked_at: dict[str, int] = {}

    def revoke(self, key_id: str, *, effective_at: int) -> None:
        if not isinstance(key_id, str) or not key_id:
            raise KMSValidationError("key_id must be a non-empty string")
        if isinstance(effective_at, bool) or not isinstance(effective_at, int):
            raise KMSValidationError("effective_at must be an int (unix ms)")
        self._revoked_at[key_id] = effective_at

    def is_revoked(self, key_id: str, *, at: int) -> bool:
        """True if ``key_id`` was revoked at or before ``at``."""
        revoked = self._revoked_at.get(key_id)
        return revoked is not None and at >= revoked

    def valid_at(self, key_id: str, *, at: int) -> bool:
        return not self.is_revoked(key_id, at=at)
