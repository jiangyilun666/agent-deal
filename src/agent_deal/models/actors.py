"""Who is acting, and in which role."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agent_deal.canonical import strict_mapping
from agent_deal.models.did import DID
from agent_deal.models.enums import Role

__all__ = ["Actor"]

_ACTOR_FIELDS = frozenset({"role", "did"})


@dataclass(frozen=True, slots=True)
class Actor:
    """A party to a trade, identified by a W3C DID.

    There is still no signature and no non-repudiation at this layer: high-value
    deployments would pair a ``did:key`` actor with a
    :class:`agent_deal.security.signatures.SignatureProvider`.  The DID is the
    stable identity key; the *authorisation* to act is enforced by guards
    (``identity.buyer`` etc.), not by the DID itself.
    """

    role: Role
    did: DID

    def __post_init__(self) -> None:
        if not isinstance(self.role, Role):
            raise TypeError(f"actor role must be Role, got {type(self.role).__name__}")
        if not isinstance(self.did, DID):
            raise TypeError(f"actor did must be DID, got {type(self.did).__name__}")

    @property
    def agent_id(self) -> str:
        """Deprecated alias for ``str(self.did)``; kept for compatibility."""
        return str(self.did)

    def to_dict(self) -> dict[str, Any]:
        return {"role": self.role.value, "did": str(self.did)}

    @classmethod
    def from_dict(cls, data: object) -> Actor:
        mapping = strict_mapping(data, _ACTOR_FIELDS, "$actor")
        return cls(role=Role(mapping["role"]), did=DID.parse(mapping["did"]))
