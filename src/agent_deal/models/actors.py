"""Who is acting, and in which role."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agent_deal.canonical import strict_mapping
from agent_deal.models.enums import Role

__all__ = ["Actor"]

_MAX_AGENT_ID = 256
_ACTOR_FIELDS = frozenset({"role", "agent_id"})


@dataclass(frozen=True, slots=True)
class Actor:
    """A party to a trade.

    Identity is a plain label (``agent://buyer-codex``).  There is no signature
    and no non-repudiation: this is documented as an honest assumption in
    SECURITY.md, not a security boundary.
    """

    role: Role
    agent_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.role, Role):
            raise TypeError(f"actor role must be Role, got {type(self.role).__name__}")
        if not isinstance(self.agent_id, str):
            raise TypeError(f"actor agent_id must be str, got {type(self.agent_id).__name__}")
        if not self.agent_id:
            raise ValueError("actor agent_id must not be empty")
        if self.agent_id != self.agent_id.strip():
            raise ValueError("actor agent_id must not have surrounding whitespace")
        if len(self.agent_id) > _MAX_AGENT_ID:
            raise ValueError(f"actor agent_id must be at most {_MAX_AGENT_ID} characters")

    def to_dict(self) -> dict[str, Any]:
        return {"role": self.role.value, "agent_id": self.agent_id}

    @classmethod
    def from_dict(cls, data: object) -> Actor:
        mapping = strict_mapping(data, _ACTOR_FIELDS, "$actor")
        return cls(role=Role(mapping["role"]), agent_id=mapping["agent_id"])
