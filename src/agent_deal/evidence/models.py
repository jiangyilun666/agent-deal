"""Evidence: an immutable record of a stored byte blob."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

__all__ = ["Evidence"]


@dataclass(frozen=True, slots=True)
class Evidence:
    """A content-addressed blob, identified by its sha256 digest.

    ``sha256_hex`` is deliberately **not** validated to be a hex digest here:
    the store is the authority on what a safe path looks like, and a
    caller-supplied :class:`Evidence` may be hostile (``get``/``verify`` then
    raise :class:`EvidencePathError`).  ``put`` / ``put_file`` always produce a
    real digest.

    ``media_type`` is ``None`` when not declared; an empty string is a distinct,
    explicitly-unknown value, so the two are kept apart (``NULL`` vs ``''`` in
    the index).
    """

    sha256_hex: str
    kind: str
    size_bytes: int
    created_at: datetime
    media_type: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.sha256_hex, str) or not self.sha256_hex.strip():
            raise ValueError("evidence sha256_hex must be a non-empty string")
        if not isinstance(self.kind, str) or not self.kind.strip():
            raise ValueError("evidence kind must be a non-empty string")
        if isinstance(self.size_bytes, bool) or not isinstance(self.size_bytes, int):
            raise TypeError("evidence size_bytes must be an int")
        if self.size_bytes < 0:
            raise ValueError("evidence size_bytes must be non-negative")
        if not isinstance(self.created_at, datetime):
            raise TypeError("evidence created_at must be a datetime")
        if self.created_at.tzinfo is None or self.created_at.utcoffset() is None:
            raise ValueError("evidence created_at must be timezone-aware")
        if self.media_type is not None and not isinstance(self.media_type, str):
            raise TypeError("evidence media_type must be a str or None")

    @property
    def uri(self) -> str:
        """The content-addressed location: ``cas://sha256/<ab>/<sha256_hex>``."""
        return f"cas://sha256/{self.sha256_hex[:2]}/{self.sha256_hex}"
