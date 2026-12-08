"""The bad fixture's subject code: a deliberately buggy `add`."""


def add(a: int, b: int) -> int:
    return a - b
