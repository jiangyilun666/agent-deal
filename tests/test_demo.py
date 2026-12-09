"""Tests for the demo script (agent_deal.demo)."""

from __future__ import annotations

import pytest

from agent_deal import demo


def test_demo_main_dispatches(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(demo, "run_scenarios", lambda name: calls.append(name) or 0)
    assert demo.main(["--scenario", "dispute-split"]) == 0
    assert calls == ["dispute-split"]


def test_demo_runs_all_scenarios(capsys: pytest.CaptureFixture) -> None:
    assert demo.run_scenarios("all") == 0
    out = capsys.readouterr().out
    for name in ("success", "dispute-refund", "dispute-split", "timeout"):
        assert f"scenario: {name}" in out


def test_summarize_branches() -> None:
    assert demo._summarize([1, 2]) == "tick -> 2 result(s)"
    assert demo._summarize("plain") == "plain"
    assert (
        demo._summarize({"status": "PROPOSED", "reserved_minor": 1})
        == "status=PROPOSED reserved_minor=1"
    )
    assert (
        demo._summarize({"kind": "log", "sha256": "abcdef"})
        == "evidence kind=log sha=abcdef…"
    )
    assert demo._summarize({"other": 1}) == '{"other": 1}'


def test_cli_helper_raises_on_failure(tmp_path) -> None:
    with pytest.raises(SystemExit):
        demo._cli(tmp_path / "x.db", demo.NOW, "deliver", "--trade-id", "x",
                  "--delivery-id", "d", "--command-id", "c")
