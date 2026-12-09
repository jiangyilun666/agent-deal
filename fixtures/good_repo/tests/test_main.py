"""The good fixture's suite: five passing tests."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from main import add  # noqa: E402


def test_add_zero() -> None:
    assert add(0, 0) == 0


def test_add_positive() -> None:
    assert add(2, 3) == 5


def test_add_negative() -> None:
    assert add(-2, -3) == -5


def test_add_mixed() -> None:
    assert add(-2, 3) == 1


def test_add_large() -> None:
    assert add(1000, 2000) == 3000
