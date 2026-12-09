"""T-SIGN: pluggable signature providers (software HMAC + keychain mock)."""

from __future__ import annotations

import pytest

from agent_deal.security import KeyringProvider, SignatureProvider, SoftwareProvider


def test_software_sign_and_verify() -> None:
    provider = SoftwareProvider({"trade-key": b"super-secret"})
    signature = provider.sign(b"payload", key_id="trade-key")
    assert signature != b"payload"
    assert provider.verify(b"payload", signature, key_id="trade-key")
    assert not provider.verify(b"tampered", signature, key_id="trade-key")


def test_software_missing_key_raises() -> None:
    with pytest.raises(KeyError):
        SoftwareProvider().sign(b"x", key_id="absent")


def test_software_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_DEAL_KEY_ENVKEY", "from-env")
    provider = SoftwareProvider()
    signature = provider.sign(b"data", key_id="envkey")
    assert provider.verify(b"data", signature, key_id="envkey")


def test_keyring_mock_roundtrip(tmp_path) -> None:
    keyring = KeyringProvider(tmp_path / "keyring.json")
    keyring.set("trade-key", b"secret-bytes")
    assert keyring.get("trade-key") == b"secret-bytes"
    signature = keyring.sign(b"payload", key_id="trade-key")
    assert keyring.verify(b"payload", signature, key_id="trade-key")
    keyring.delete("trade-key")
    with pytest.raises(KeyError):
        keyring.get("trade-key")


def test_keyring_mock_handles_missing_file(tmp_path) -> None:
    keyring = KeyringProvider(tmp_path / "missing.json")
    with pytest.raises(KeyError):
        keyring.get("nope")
    assert keyring.path == tmp_path / "missing.json"


def test_providers_satisfy_protocol() -> None:
    assert isinstance(SoftwareProvider(), SignatureProvider)
    assert isinstance(KeyringProvider(), SignatureProvider)


def test_keyring_corrupt_file(tmp_path) -> None:
    path = tmp_path / "keyring.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(KeyError):
        KeyringProvider(path).get("k")
