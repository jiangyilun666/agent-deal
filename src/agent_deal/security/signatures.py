"""Pluggable signing for events and audit exports.

There was never a hard-coded HMAC in agent-deal: the event chain is a plain
sha256 hash chain (see ``hashing.py``).  This module adds the *signature*
layer a regulated deployment asks for:

- :class:`SoftwareProvider` — HMAC-SHA256 with injected or environment keys.
- :class:`KeyringProvider`  — a **mock** OS keychain.  Python's standard library
  exposes no portable keychain API (Windows needs ``win32cred``, macOS the
  Security framework, Linux ``libsecret``), so this persists secrets in a JSON
  file under the user config directory and is explicitly labelled a stand-in.

A hardware root of trust (TPM / Secure Enclave) plugs in by implementing
:class:`SignatureProvider`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import pathlib
from typing import Protocol, runtime_checkable

__all__ = ["KeyringProvider", "SignatureProvider", "SoftwareProvider"]


@runtime_checkable
class SignatureProvider(Protocol):
    """Sign bytes under a named key, and verify them."""

    def sign(self, data: bytes, *, key_id: str) -> bytes:
        ...

    def verify(self, data: bytes, signature: bytes, *, key_id: str) -> bool:
        ...


def _env_key(key_id: str) -> bytes | None:
    name = "AGENT_DEAL_KEY_" + key_id.upper().replace("-", "_")
    value = os.environ.get(name)
    return value.encode("utf-8") if value else None


class SoftwareProvider:
    """HMAC-SHA256 over injected keys, falling back to ``AGENT_DEAL_KEY_<ID>``."""

    __slots__ = ("_keys",)

    def __init__(self, keys: dict[str, bytes] | None = None) -> None:
        self._keys = {name: bytes(secret) for name, secret in (keys or {}).items()}

    def key_material(self, key_id: str) -> bytes:
        key = self._keys.get(key_id) or _env_key(key_id)
        if key is None:
            raise KeyError(f"no key material for {key_id!r}")
        return key

    def sign(self, data: bytes, *, key_id: str) -> bytes:
        return hmac.new(self.key_material(key_id), bytes(data), hashlib.sha256).digest()

    def verify(self, data: bytes, signature: bytes, *, key_id: str) -> bool:
        expected = self.sign(data, key_id=key_id)
        return hmac.compare_digest(expected, bytes(signature))


class KeyringProvider:
    """A mock OS keychain: secrets live in a JSON file, not in hardware.

    This exists so a deployment can *wire the interface* today and swap in a
    real provider (``win32cred`` / Keychain / libsecret / a KMS) tomorrow.  Do
    not present it as a hardware root of trust.
    """

    __slots__ = ("_path",)

    def __init__(self, path: pathlib.Path | None = None) -> None:
        self._path = path or (pathlib.Path.home() / ".agent-deal" / "keyring.json")

    @property
    def path(self) -> pathlib.Path:
        return self._path

    def _load(self) -> dict[str, str]:
        if not self._path.exists():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}

    def _save(self, data: dict[str, str]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")

    def set(self, key_id: str, secret: bytes) -> None:
        data = self._load()
        data[key_id] = bytes(secret).hex()
        self._save(data)

    def delete(self, key_id: str) -> None:
        data = self._load()
        data.pop(key_id, None)
        self._save(data)

    def get(self, key_id: str) -> bytes:
        value = self._load().get(key_id)
        if value is None:
            raise KeyError(f"no secret stored for {key_id!r}")
        return bytes.fromhex(value)

    def sign(self, data: bytes, *, key_id: str) -> bytes:
        return hmac.new(self.get(key_id), bytes(data), hashlib.sha256).digest()

    def verify(self, data: bytes, signature: bytes, *, key_id: str) -> bool:
        expected = self.sign(data, key_id=key_id)
        return hmac.compare_digest(expected, bytes(signature))
