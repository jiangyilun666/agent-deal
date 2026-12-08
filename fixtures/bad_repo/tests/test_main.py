"""The bad fixture's suite: five tests, exactly two failing."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from main import add  # noqa: E402


def test_zero() -> None:
    assert add(0, 0) == 0  # passes


def test_subtraction_works() -> None:
    assert add(5, 3) == 2  # passes, because the buggy add subtracts


def test_add_positive() -> None:
    assert add(2, 3) == 5  # FAILS


def test_add_negative() -> None:
    assert add(-2, -3) == -5  # FAILS


def test_large() -> None:
    assert add(1000, 2000) == -1000  # passes
