"""Key providers: the hardware trust root abstraction (AWS/GCP KMS shaped)."""

from __future__ import annotations

from agent_deal.trust.kms import (
    KeyProvider,
    KMSInvalidKeyUsageError,
    KMSInvalidSignature,
    KMSNotFoundError,
    KMSValidationError,
    MessageType,
    MockAWSKMS,
    MockGCPKMS,
    SigningAlgorithmSpec,
)

__all__ = [
    "KMSInvalidKeyUsageError",
    "KMSInvalidSignature",
    "KMSNotFoundError",
    "KMSValidationError",
    "KeyProvider",
    "MessageType",
    "MockAWSKMS",
    "MockGCPKMS",
    "SigningAlgorithmSpec",
]
