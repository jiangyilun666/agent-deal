"""T-TRUST: AWS KMS / GCP KMS shaped adapters over the Ed25519 extension."""

from __future__ import annotations

import base64
import hashlib

import pytest

from agent_deal.trust import (
    KMSInvalidKeyUsageError,
    KMSNotFoundError,
    KMSValidationError,
    MessageType,
    MockAWSKMS,
    MockGCPKMS,
    SigningAlgorithmSpec,
)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _aws_request(message: bytes, **overrides: object) -> dict:
    request = {
        "KeyId": "key-1",
        "Message": _b64(message),
        "MessageType": MessageType.RAW.value,
        "SigningAlgorithm": SigningAlgorithmSpec.ED25519_SHA_512.value,
    }
    request.update(overrides)
    return request


def test_aws_create_describe_sign_verify() -> None:
    kms = MockAWSKMS()
    created = kms.create_key("key-1")
    assert created["KeyMetadata"]["KeyUsage"] == "SIGN_VERIFY"
    assert created["KeyMetadata"]["KeySpec"] == "ED25519"
    described = kms.describe_key("key-1")["KeyMetadata"]
    assert described["KeyState"] == "Enabled"

    request = _aws_request(b"fund trd_1")
    response = kms.sign(request)
    assert response["SigningAlgorithm"] == "ED25519_SHA_512"
    assert kms.verify({**request, "Signature": response["Signature"]})
    assert not kms.verify({**_aws_request(b"other"), "Signature": response["Signature"]})


def test_aws_digest_message_type() -> None:
    kms = MockAWSKMS()
    kms.create_key("key-1")
    digest = hashlib.sha512(b"payload").digest()
    signature = kms.sign(_aws_request(digest, MessageType="DIGEST"))
    assert kms.verify(_aws_request(digest, MessageType="DIGEST", Signature=signature["Signature"]))


def test_aws_unknown_key_error_code() -> None:
    with pytest.raises(KMSNotFoundError) as caught:
        MockAWSKMS().describe_key("missing")
    assert caught.value.code == "NotFoundException"


def test_aws_bad_algorithm() -> None:
    kms = MockAWSKMS()
    kms.create_key("key-1")
    with pytest.raises(KMSInvalidKeyUsageError):
        kms.sign(_aws_request(b"x", SigningAlgorithm="ECDSA_SHA_256"))


def test_aws_bad_message_type() -> None:
    kms = MockAWSKMS()
    kms.create_key("key-1")
    with pytest.raises(KMSValidationError):
        kms.sign(_aws_request(b"x", MessageType="BOGUS"))


def test_aws_duplicate_key_rejected() -> None:
    kms = MockAWSKMS()
    kms.create_key("key-1")
    with pytest.raises(KMSValidationError):
        kms.create_key("key-1")


def test_aws_bad_base64_rejected() -> None:
    kms = MockAWSKMS()
    kms.create_key("key-1")
    with pytest.raises(KMSValidationError):
        kms.sign(_aws_request(b"x", Message="!!not-base64!!"))


def test_gcp_create_describe_sign_verify() -> None:
    kms = MockGCPKMS()
    name = "projects/p/locations/l/keyRings/r/cryptoKeys/k"
    created = kms.create_key(name)
    assert created["purpose"] == "ASYMMETRIC_SIGN"
    assert kms.describe_key(name)["algorithm"] == "EC_SIGN_ED25519"

    digest = hashlib.sha256(b"fund trd_1").digest()
    request = {"name": name, "digest": {"sha256": _b64(digest)}}
    response = kms.sign(request)
    assert kms.verify({**request, "signature": response["signature"]})
    assert not kms.verify(
        {"name": name, "digest": {"sha256": _b64(hashlib.sha256(b"other").digest())},
         "signature": response["signature"]}
    )


def test_gcp_unknown_key() -> None:
    with pytest.raises(KMSNotFoundError) as caught:
        MockGCPKMS().describe_key("missing")
    assert caught.value.code == "NotFoundException"


def test_gcp_missing_digest() -> None:
    kms = MockGCPKMS()
    kms.create_key("key")
    with pytest.raises(KMSValidationError):
        kms.sign({"name": "key"})
