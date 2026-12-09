"""Integer money.

Amounts are integers in the currency's minor unit (cents, fen, satoshi-like
units -- we never interpret them).  There is no float anywhere:

* ``12.00 USD`` is ``Amount(minor=1200, currency="USD")``,
* a float is a caller bug and is rejected, not rounded,
* a negative amount is rejected: direction is carried by the *event type*
  (``refund`` vs ``release``), never by a minus sign.

``split`` is the one piece of arithmetic that could quietly lose money, so its
rounding rule is pinned by the design and by a test table:

    released = amount * seller_bps // 10000
    refunded = amount - released          # the remainder goes to the buyer
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agent_deal.canonical import strict_mapping

__all__ = ["Amount", "MAX_SELLER_BPS", "split"]

MAX_SELLER_BPS = 10_000
_CURRENCY = re.compile(r"\A[A-Za-z]{3}\Z")
_AMOUNT_FIELDS = frozenset({"minor", "currency"})


@dataclass(frozen=True, slots=True)
class Amount:
    """A non-negative integer amount in one currency.

    Currency codes are 3 ASCII letters, normalized to upper case.  We do not
    validate against an ISO 4217 table on purpose: the table would be a
    dependency, and the code is only used for *equality* between the terms, the
    events and the ledger.
    """

    minor: int
    currency: str

    def __post_init__(self) -> None:
        # bool is a subclass of int; True is never a valid amount.
        if isinstance(self.minor, bool) or not isinstance(self.minor, int):
            raise TypeError(
                f"amount must be an int of minor units, got {type(self.minor).__name__}"
            )
        if self.minor < 0:
            raise ValueError("amount must be non-negative; direction is carried by the event type")
        if not isinstance(self.currency, str):
            raise TypeError(f"currency must be str, got {type(self.currency).__name__}")
        if not _CURRENCY.match(self.currency):
            raise ValueError(f"currency must be 3 ASCII letters, got {self.currency!r}")
        object.__setattr__(self, "currency", self.currency.upper())

    def __add__(self, other: Amount) -> Amount:
        if not isinstance(other, Amount):
            raise TypeError(f"cannot add Amount and {type(other).__name__}")
        self._require_same_currency(other)
        return Amount(self.minor + other.minor, self.currency)

    def _require_same_currency(self, other: Amount) -> None:
        if self.currency != other.currency:
            raise ValueError(f"currency mismatch: {self.currency} vs {other.currency}")

    def to_dict(self) -> dict[str, Any]:
        return {"minor": self.minor, "currency": self.currency}

    @classmethod
    def from_dict(cls, data: object) -> Amount:
        mapping = strict_mapping(data, _AMOUNT_FIELDS, "$amount")
        return cls(minor=mapping["minor"], currency=mapping["currency"])


def split(amount: Amount, seller_bps: int) -> tuple[Amount, Amount]:
    """Split ``amount`` between seller (release) and buyer (refund).

    Args:
        amount: the escrowed amount.
        seller_bps: seller's share in basis points, ``0..10000``.

    Returns:
        ``(released, refunded)`` with ``released.minor + refunded.minor ==
        amount.minor``.  The rounding remainder always goes to the buyer, so a
        split can never pay out more than was escrowed.
    """
    if isinstance(seller_bps, bool) or not isinstance(seller_bps, int):
        raise TypeError(f"seller_bps must be int, got {type(seller_bps).__name__}")
    if not 0 <= seller_bps <= MAX_SELLER_BPS:
        raise ValueError(f"seller_bps must be within 0..{MAX_SELLER_BPS}, got {seller_bps}")

    released_minor = amount.minor * seller_bps // MAX_SELLER_BPS
    return (
        Amount(released_minor, amount.currency),
        Amount(amount.minor - released_minor, amount.currency),
    )
