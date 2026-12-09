"""T-MONEY: integer money and the split rounding table (DESIGN.md §10)."""

from __future__ import annotations

import pytest

from agent_deal import CanonicalizationError
from agent_deal.models import Amount, split


def usd(minor: int) -> Amount:
    return Amount(minor=minor, currency="USD")


# --- construction ---------------------------------------------------------


def test_amount_keeps_minor_units_as_int() -> None:
    amount = usd(12000)
    assert amount.minor == 12000
    assert amount.currency == "USD"


def test_currency_is_uppercased() -> None:
    assert usd(1).currency == "USD"
    assert Amount(minor=1, currency="usd").currency == "USD"
    assert Amount(minor=1, currency="usd") == Amount(minor=1, currency="USD")


@pytest.mark.parametrize("bad", [12.0, 12.5, True, False, "12000", None, [12]])
def test_float_and_non_int_amounts_are_rejected(bad: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        Amount(minor=bad, currency="USD")  # type: ignore[arg-type]


def test_negative_amount_is_rejected() -> None:
    # Direction is carried by the event type (refund vs release), never a minus sign.
    with pytest.raises(ValueError, match="non-negative"):
        usd(-1)


@pytest.mark.parametrize("bad", ["US", "USDD", "U5D", "ÜSD", "", "USD ", 123, None])
def test_bad_currency_is_rejected(bad: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        Amount(minor=1, currency=bad)  # type: ignore[arg-type]


def test_add_requires_same_currency() -> None:
    assert usd(1) + usd(2) == usd(3)
    with pytest.raises(ValueError, match="currency mismatch"):
        usd(1) + Amount(minor=1, currency="EUR")
    with pytest.raises(TypeError):
        usd(1) + 1  # type: ignore[operator]


def test_amount_round_trip() -> None:
    amount = usd(12000)
    assert Amount.from_dict(amount.to_dict()) == amount


def test_amount_rejects_unknown_and_missing_fields() -> None:
    with pytest.raises(CanonicalizationError, match="unknown_field"):
        Amount.from_dict({"minor": 1, "currency": "USD", "why": "extra"})
    with pytest.raises(CanonicalizationError, match="missing_field"):
        Amount.from_dict({"minor": 1})


# --- split: the six-row table from the design -----------------------------


@pytest.mark.parametrize(
    ("minor", "seller_bps", "expected_released", "expected_refunded", "why"),
    [
        (12000, 5000, 6000, 6000, "clean halves"),
        (12001, 5000, 6000, 6001, "1 minor unit remainder goes to buyer"),
        (999, 3333, 332, 667, "floor, remainder to buyer"),
        (1, 5000, 0, 1, "degenerates to full refund"),
        (1, 10000, 1, 0, "degenerates to full release"),
        (100, 0, 0, 100, "zero bps is a full refund"),
    ],
)
def test_split_table(
    minor: int,
    seller_bps: int,
    expected_released: int,
    expected_refunded: int,
    why: str,
) -> None:
    released, refunded = split(usd(minor), seller_bps)
    assert released == usd(expected_released), why
    assert refunded == usd(expected_refunded), why
    assert released.minor + refunded.minor == minor, why


@pytest.mark.parametrize("seller_bps", [0, 1, 3333, 4999, 5000, 5001, 9999, 10000])
def test_split_never_loses_or_invents_money(seller_bps: int) -> None:
    for minor in (0, 1, 7, 999, 1000, 1001, 12345, 10**9 + 1):
        released, refunded = split(usd(minor), seller_bps)
        assert released.minor + refunded.minor == minor
        assert released.currency == refunded.currency == "USD"
        assert 0 <= released.minor <= minor
        assert 0 <= refunded.minor <= minor


def test_split_remainder_always_goes_to_buyer() -> None:
    # 10001 * 3333 = 33_333_333 -> // 10000 = 3333, the 3333 remainder goes to the buyer.
    released, refunded = split(usd(10001), 3333)
    assert released.minor == 3333
    assert refunded.minor == 6668
    assert released.minor + refunded.minor == 10001


def test_split_zero_amount() -> None:
    released, refunded = split(usd(0), 5000)
    assert released.minor == 0
    assert refunded.minor == 0


@pytest.mark.parametrize("bad", [-1, 10001, -10000])
def test_split_bps_out_of_range_is_rejected(bad: int) -> None:
    with pytest.raises(ValueError, match="seller_bps"):
        split(usd(100), bad)


@pytest.mark.parametrize("bad", [True, 0.5, "5000", None])
def test_split_bps_must_be_int(bad: object) -> None:
    with pytest.raises(TypeError):
        split(usd(100), bad)  # type: ignore[arg-type]
