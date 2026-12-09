"""Content-addressed evidence storage (CAS), standard library only.

This class **only** puts bytes on disk and verifies them.  It does not append
events to the trade store: sequencing "write evidence bytes, then append the
``EvidenceAttached`` event" is the P5 engine's job and is deliberately left out
here so nothing can half-apply the two steps by accident.

TODO(engine): that byte-then-event pair is not yet atomic across the two
stores.  ``put`` is idempotent (write-once, verified reuse), so the retry story
is safe; P5 must simply *always* put before it appends.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from agent_deal.clock import Clock, SystemClock
from agent_deal.errors import (
    EvidenceIntegrityError,
    EvidenceNotFound,
    EvidencePathError,
)
from agent_deal.evidence.models import Evidence
from agent_deal.hashing import is_hex_digest, sha256_hex

__all__ = ["EvidenceIndex", "EvidenceStore"]

_CHUNK = 8192


def _require_kind(kind: object) -> str:
    if not isinstance(kind, str) or not kind.strip():
        raise ValueError("evidence kind must be a non-empty string")
    return kind


def _hash_file(path: Path) -> str:
    """Stream the file in 8 KiB chunks; never materialise it whole."""
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(_CHUNK)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _normalized(path: Path) -> str:
    """Canonical, case-folded, ``\\\\?\\``-stripped form for containment checks.

    Windows' ``Path.resolve()`` returns an extended-length ``\\\\?\\C:\\...``
    prefix for paths that already exist and a plain ``C:\\...`` for paths that
    do not, so two resolves of the *same* location can compare as different
    drives.  Stripping the prefix and folding case makes the comparison stable.
    """
    text = str(path)
    if text.startswith("\\\\?\\"):
        text = text[4:]
    return os.path.normcase(text)


@runtime_checkable
class EvidenceIndex(Protocol):
    """Write-only metadata index for evidence; implemented by the SQLite store.

    The :class:`EvidenceStore` treats this as an optional sink: when it is
    absent, blobs are stored but not indexed (CAS-only).
    """

    def record_evidence(
        self,
        *,
        sha256: str,
        kind: str,
        size_bytes: int,
        media_type: str | None,
        created_at: datetime,
    ) -> None:
        """Record (or dedupe) one blob's metadata, keyed by digest."""
        ...


class EvidenceStore:
    """Content-addressed byte storage rooted at ``root/cas/<ab>/<digest>``.

    Args:
        root: directory that will hold ``cas/``.  Resolved once at construction;
            a symlinked root is rejected and every blob path is checked to stay
            inside the root.
        clock: source of ``created_at`` stamps for new evidence.
        index: optional metadata sink; when given, every ``put``/``put_file``
            also records the blob's metadata (including ``media_type``).
    """

    def __init__(
        self,
        root: str | Path,
        clock: Clock | None = None,
        index: EvidenceIndex | None = None,
    ) -> None:
        root_path = Path(root)
        if root_path.is_symlink():
            raise EvidencePathError(f"evidence root must not be a symlink: {root_path!s}")
        self._root = root_path.resolve()
        self._clock = clock if clock is not None else SystemClock()
        self._index = index
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def root(self) -> Path:
        return self._root

    def put(self, data: bytes, kind: str, media_type: str | None = None) -> Evidence:
        """Store ``data`` and return its :class:`Evidence` record.

        Idempotent: if the digest already exists it is verified and reused.
        """
        _require_kind(kind)
        if isinstance(data, bytearray):
            data = bytes(data)
        if not isinstance(data, bytes):
            raise TypeError(f"put expects bytes, got {type(data).__name__}")

        digest = sha256_hex(data)
        path = self._cas_path(digest)
        self._publish(path, lambda target: target.write_bytes(data))
        self._verify_stored(path, digest)
        evidence = Evidence(
            sha256_hex=digest,
            kind=kind,
            size_bytes=len(data),
            created_at=self._clock.now(),
            media_type=media_type,
        )
        self._record_index(evidence)
        return evidence

    def put_file(
        self,
        path: str | Path,
        kind: str,
        media_type: str | None = None,
    ) -> Evidence:
        """Store a file by streaming it (hash pass + copy pass), memory-safe."""
        _require_kind(kind)
        source = Path(path)
        if not source.is_file():
            raise EvidenceNotFound(f"no file to read at {path!s}")

        digest = _hash_file(source)
        dest = self._cas_path(digest)
        self._publish(dest, lambda target: self._stream_copy(source, target))
        self._verify_stored(dest, digest)
        evidence = Evidence(
            sha256_hex=digest,
            kind=kind,
            size_bytes=source.stat().st_size,
            created_at=self._clock.now(),
            media_type=media_type,
        )
        self._record_index(evidence)
        return evidence

    def _record_index(self, evidence: Evidence) -> None:
        if self._index is not None:
            self._index.record_evidence(
                sha256=evidence.sha256_hex,
                kind=evidence.kind,
                size_bytes=evidence.size_bytes,
                media_type=evidence.media_type,
                created_at=evidence.created_at,
            )

    def _publish(self, dest: Path, write_fn: Callable[[Path], object]) -> bool:
        """Write ``dest`` atomically and return True if this caller published it.

        The content is written to a unique temp file first, then hard-linked
        into place with :func:`os.link`.  ``os.link`` fails atomically if the
        destination already exists, so a concurrent put can never observe a
        half-written blob -- unlike ``O_EXCL``, which creates the destination
        *before* the bytes land and lets a racer read a partial file.  Returns
        ``False`` when someone else published first (the caller then re-uses
        the winner's bytes).
        """
        dest.parent.mkdir(parents=True, exist_ok=True)
        temp = dest.parent / f".tmp-{os.getpid()}-{secrets.token_hex(8)}"
        try:
            write_fn(temp)
            os.link(temp, dest)
        except FileExistsError:
            return False
        finally:
            temp.unlink(missing_ok=True)
        return True

    @staticmethod
    def _stream_copy(source: Path, dest: Path) -> None:
        with open(source, "rb") as incoming, open(dest, "wb") as handle:
            shutil.copyfileobj(incoming, handle, length=_CHUNK)

    def get(self, evidence: Evidence) -> bytes:
        """Read the bytes back and re-verify their hash.

        Raises:
            EvidencePathError: the digest is not a safe hex digest.
            EvidenceNotFound: no bytes are stored under this digest.
            EvidenceIntegrityError: the stored bytes no longer hash to the digest.
        """
        path = self._cas_path(evidence.sha256_hex)
        if not path.is_file():
            raise EvidenceNotFound(f"no evidence stored under {evidence.sha256_hex}")
        data = path.read_bytes()
        if sha256_hex(data) != evidence.sha256_hex:
            raise EvidenceIntegrityError(
                f"stored bytes do not hash to {evidence.sha256_hex}"
            )
        return data

    def verify(self, evidence: Evidence) -> None:
        """Re-hash the stored bytes; raise on mismatch, return ``None`` on success."""
        self.verify_digest(evidence.sha256_hex)

    def verify_digest(self, sha256_hex: str) -> None:
        """Re-hash the blob stored under ``sha256_hex``; raise on any problem.

        This is the cheap "does this digest resolve?" check used by
        ``validate_verification_result`` -- it never materialises the bytes.
        """
        path = self._cas_path(sha256_hex)
        if not path.is_file():
            raise EvidenceNotFound(f"no evidence stored under {sha256_hex}")
        self._verify_stored(path, sha256_hex)

    def _verify_stored(self, path: Path, digest: str) -> None:
        if _hash_file(path) != digest:
            raise EvidenceIntegrityError(f"stored bytes do not hash to {digest}")

    def _cas_path(self, digest: str) -> Path:
        """Map a digest to ``root/cas/<ab>/<digest>``, refusing anything unsafe."""
        if not isinstance(digest, str) or not is_hex_digest(digest):
            raise EvidencePathError(f"digest must be a 64-hex sha256, got {digest!r}")
        relative = Path("cas") / digest[:2] / digest
        resolved = (self._root / relative).resolve()
        self._ensure_within_root(resolved)
        return resolved

    def _ensure_within_root(self, resolved: Path) -> None:
        """Reject any blob path that resolves outside the store root.

        The digest is always hex, so the only way this fires is a symlinked
        ``cas``/``<ab>`` component redirecting the blob elsewhere.
        """
        root = _normalized(self._root)
        candidate = _normalized(resolved)
        if candidate != root and not candidate.startswith(root + os.sep):
            raise EvidencePathError(f"evidence path escapes the CAS root: {resolved!s}")
