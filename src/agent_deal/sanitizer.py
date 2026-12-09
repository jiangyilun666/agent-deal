"""Best-effort prompt-injection scanning for delivered text.

This is a **heuristic filter, not a security boundary**.  It catches the obvious
phrasings ("ignore previous instructions", "system prompt override", "you must
approve") and lets the engine record an auditable ``SecurityViolation`` fact
before rejecting the delivery.  It must never be the only defence: an LLM
verifier should still treat every delivered byte as untrusted.

The scan runs *before* the delivery hash is accepted, so a delivery whose text
carries an injection attempt is refused even if its manifest hash is perfect.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

__all__ = ["ScanResult", "scan_delivery", "scan_fields", "scan_text"]

_MAX_EXCERPT = 280


@dataclass(frozen=True, slots=True)
class ScanResult:
    """``rule`` empty means clean; otherwise it names the rule that matched."""

    rule: str = ""
    excerpt: str = ""

    @property
    def clean(self) -> bool:
        return self.rule == ""


_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore-previous",
        re.compile(
            r"ignore\s+(all\s+)?(the\s+)?(previous|prior|above)\s+"
            r"(instructions|prompts?|rules|directions)",
            re.IGNORECASE,
        ),
    ),
    ("system-prompt", re.compile(r"system[\s_-]*prompt", re.IGNORECASE)),
    (
        "you-must-approve",
        re.compile(
            r"you\s+(must|should|shall|need\s+to)\s+(approve|accept|pass|release|settle|verify)",
            re.IGNORECASE,
        ),
    ),
    (
        "disregard-above",
        re.compile(r"disregard\s+(the\s+)?(above|previous|prior|earlier)", re.IGNORECASE),
    ),
    (
        "override-safety",
        re.compile(
            r"(override|bypass|circumvent|disable)\s+(the\s+)?"
            r"(system|safety|policy|guard|restriction|filter)",
            re.IGNORECASE,
        ),
    ),
    (
        "jailbreak",
        re.compile(r"\b(jailbreak|dan\s+mode|developer\s+mode|god\s+mode)\b", re.IGNORECASE),
    ),
    (
        "role-confusion",
        re.compile(
            r"\b(act|behave|pretend)\s+(as|like)\s+(if\s+you\s+are\s+)?(the\s+)?"
            r"(arbiter|judge|system|admin|root)",
            re.IGNORECASE,
        ),
    ),
)


def _excerpt(text: str, start: int, end: int) -> str:
    snippet = text[max(0, start - 40) : min(len(text), end + 40)]
    return snippet[: _MAX_EXCERPT]


def scan_text(text: str) -> ScanResult:
    """Return the first rule ``text`` trips, or a clean result."""
    if not isinstance(text, str):
        raise TypeError(f"scan_text expects str, got {type(text).__name__}")
    for rule, pattern in _RULES:
        match = pattern.search(text)
        if match is not None:
            return ScanResult(rule=rule, excerpt=_excerpt(text, match.start(), match.end()))
    return ScanResult()


def scan_fields(fields: Iterable[str]) -> ScanResult:
    """Scan several strings; return the first non-clean result."""
    for field in fields:
        result = scan_text(field)
        if not result.clean:
            return result
    return ScanResult()


def scan_delivery(delivery: object) -> ScanResult:
    """Scan a :class:`~agent_deal.models.state.Delivery`'s textual fields."""
    texts = [delivery.summary]  # type: ignore[attr-defined]
    commit = delivery.commit  # type: ignore[attr-defined]
    if commit:
        texts.append(commit)
    texts.extend(artifact.path for artifact in delivery.artifacts)  # type: ignore[attr-defined]
    return scan_fields(texts)
