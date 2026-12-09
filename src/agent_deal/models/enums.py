"""Enumerations shared by the domain model."""

from __future__ import annotations

from enum import StrEnum

__all__ = ["ArbitrationAction", "Role", "TERMINAL_STATUSES", "TradeStatus"]


class TradeStatus(StrEnum):
    """The eight states of a deal.

    ``str``-valued so that it serializes as ``"DISPUTED"`` and compares equal to
    the plain string, while still giving the code base a closed set.
    """

    PROPOSED = "PROPOSED"
    ESCROWED = "ESCROWED"
    DELIVERED = "DELIVERED"
    VERIFIED = "VERIFIED"
    DISPUTED = "DISPUTED"
    SETTLED = "SETTLED"
    REFUNDED = "REFUNDED"
    CANCELLED = "CANCELLED"

    @property
    def is_terminal(self) -> bool:
        """True for the three states a trade can never leave."""
        return self in TERMINAL_STATUSES


#: ``SETTLED`` / ``REFUNDED`` / ``CANCELLED``.  A split lands in ``SETTLED``
#: with ``outcome="split"`` and ``refunded_minor > 0`` (DESIGN.md D1).
TERMINAL_STATUSES: frozenset[TradeStatus] = frozenset(
    {TradeStatus.SETTLED, TradeStatus.REFUNDED, TradeStatus.CANCELLED}
)


class ArbitrationAction(StrEnum):
    """What an arbiter decided to do with the escrowed amount."""

    RELEASE = "release"
    REFUND = "refund"
    SPLIT = "split"


class Role(StrEnum):
    """Minimal role model: who is allowed to send which command.

    ``SYSTEM`` (timeout driver) is deliberately absent until P5 introduces the
    timeout commands that need it.
    """

    BUYER = "BUYER"
    SELLER = "SELLER"
    ARBITER = "ARBITER"
