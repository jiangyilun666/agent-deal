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


def test_aws_request_validation_errors() -> None:
    kms = MockAWSKMS()
    with pytest.raises(KMSValidationError, match="KeyId"):
        kms.create_key("")
    kms.create_key("key-1")
    assert len(kms.public_key("key-1")) == 32
    with pytest.raises(KMSValidationError, match="KeyId is required"):
        kms.sign({"Message": _b64(b"x")})
    with pytest.raises(KMSValidationError, match="Message is required"):
        kms.sign({"KeyId": "key-1"})
    with pytest.raises(KMSValidationError, match="KeyId is required"):
        kms.verify({"Message": _b64(b"x")})
    with pytest.raises(KMSValidationError, match="Signature is required"):
        kms.verify(_aws_request(b"x"))


def test_gcp_request_validation_errors() -> None:
    kms = MockGCPKMS()
    with pytest.raises(KMSValidationError, match="key name"):
        kms.create_key("")
    kms.create_key("key")
    assert len(kms.public_key("key")) == 32
    with pytest.raises(KMSValidationError, match="name is required"):
        kms.sign({})
    with pytest.raises(KMSValidationError, match="digest.sha256"):
        kms.sign({"name": "key"})
    with pytest.raises(KMSValidationError, match="name is required"):
        kms.verify({})
    with pytest.raises(KMSValidationError, match="digest.sha256"):
        kms.verify({"name": "key"})
    with pytest.raises(KMSValidationError, match="signature is required"):
        kms.verify({"name": "key", "digest": {"sha256": _b64(b"x")}})


def test_revocation_list_validity_window() -> None:
    from agent_deal.trust.kms import RevocationList

    crl = RevocationList()
    assert crl.valid_at("key", at=10)
    crl.revoke("key", effective_at=100)
    assert crl.is_revoked("key", at=100)
    assert crl.valid_at("key", at=99)
    assert not crl.valid_at("key", at=101)
    with pytest.raises(KMSValidationError, match="key_id"):
        crl.revoke("", effective_at=100)
    with pytest.raises(KMSValidationError, match="effective_at"):
        crl.revoke("key", effective_at=True)
