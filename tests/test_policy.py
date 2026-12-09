"""T-POLICY: the AST-sandboxed policy DSL."""

from __future__ import annotations

import pytest

from agent_deal import PolicyRef, TradeStatus
from agent_deal.policy import PolicyDSLError, PolicyEngine, evaluate
from tests.factories import ARBITER, BUYER, SELLER, TRADE_ID, make_terms
from tests.test_engine import make_delivery, make_engine


def test_evaluate_arithmetic_and_ternary() -> None:
    assert evaluate("a + b * 2", {"a": 1, "b": 3}) == 7
    assert evaluate("min(9000, 100 + 5) if x > 0 else 0", {"x": 1}) == 105
    assert evaluate("'yes' if failures == 0 else 'no'", {"failures": 0}) == "yes"


def test_evaluate_boolean_and_comparison() -> None:
    assert evaluate("a >= 1 and b < 5", {"a": 2, "b": 3}) is True
    assert evaluate("1 < a < 5", {"a": 3}) is True
    assert evaluate("'x' in items", {"items": ["x", "y"]}) is True


@pytest.mark.parametrize(
    "source",
    [
        "__import__('os').system('echo hi')",
        "open('/etc/passwd').read()",
        "lambda: 1",
        "[item for item in [1, 2]]",
        "(1).__class__",
        "exec('x = 1')",
        "globals()",
        "str.format('x')",
    ],
)
def test_sandbox_blocks_malicious_policies(source: str) -> None:
    with pytest.raises(PolicyDSLError):
        PolicyEngine().register_verification("bad", source)


def test_unknown_name_is_a_policy_error() -> None:
    with pytest.raises(PolicyDSLError):
        evaluate("missing_name > 1", {})


def test_register_and_fetch_policies() -> None:
    engine = PolicyEngine()
    engine.register_verification("strict", "reserved_minor >= 1000")
    engine.register_arbitration("refund", "{'action': 'refund'}")
    assert engine.names() == (("strict",), ("refund",))
    with pytest.raises(PolicyDSLError):
        engine.verification("missing")


def test_different_trades_use_different_policies(tmp_path) -> None:
    engine, store, ledger, evidence, registry, clock, ids = make_engine(tmp_path)
    policies = PolicyEngine()
    strict = policies.register_verification("strict", "reserved_minor >= 999999")
    lenient = policies.register_verification("lenient", "reserved_minor >= 0")
    registry.register("policy.strict", "1.0.0", lambda: strict)
    registry.register("policy.lenient", "1.0.0", lambda: lenient)

    for trade_id, policy in (("trd_strict", "policy.strict"), ("trd_lenient", "policy.lenient")):
        terms = make_terms(
            required_evidence_kinds=(),
            verification_policy=PolicyRef(policy, "1.0.0"),
        )
        engine.propose(trade_id=trade_id, buyer=BUYER, seller=SELLER, terms=terms,
                       command_id=f"{trade_id}:p")
        engine.fund(trade_id=trade_id, actor=BUYER, command_id=f"{trade_id}:f")
        engine.deliver(trade_id=trade_id, actor=SELLER, delivery=make_delivery(),
                       command_id=f"{trade_id}:d")

    strict_view = engine.verify(trade_id="trd_strict", actor=BUYER, command_id="s:v")
    lenient_view = engine.verify(trade_id="trd_lenient", actor=BUYER, command_id="l:v")

    assert strict_view.status is TradeStatus.DISPUTED  # policy failed
    assert lenient_view.status is TradeStatus.VERIFIED  # policy passed


def test_policy_arbiter_decides(tmp_path) -> None:
    engine, store, ledger, evidence, registry, clock, ids = make_engine(tmp_path)
    policies = PolicyEngine()
    policies.register_verification("fail", "reserved_minor < 0")
    arbiter = policies.register_arbitration(
        "split", "{'action': 'split', 'seller_bps': min(9000, 4000)}"
    )
    registry.register("policy.fail", "1.0.0", lambda: policies.verification("fail"))
    registry.register("policy.split", "1.0.0", lambda: arbiter)

    terms = make_terms(
        required_evidence_kinds=(),
        verification_policy=PolicyRef("policy.fail", "1.0.0"),
        arbitration_policy=PolicyRef("policy.split", "1.0.0"),
    )
    engine.propose(trade_id=TRADE_ID, buyer=BUYER, seller=SELLER, terms=terms, command_id="p")
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="f")
    engine.deliver(trade_id=TRADE_ID, actor=SELLER, delivery=make_delivery(), command_id="d")
    engine.verify(trade_id=TRADE_ID, actor=BUYER, command_id="v")
    view = engine.arbitrate(trade_id=TRADE_ID, actor=ARBITER, command_id="a")
    assert view.status is TradeStatus.SETTLED
    assert view.released_minor == 4800
    assert view.refunded_minor == 7200


def test_evaluate_all_operators_and_literals() -> None:
    assert evaluate("-a", {"a": 3}) == -3
    assert evaluate("a - b", {"a": 5, "b": 2}) == 3
    assert evaluate("a // b", {"a": 5, "b": 2}) == 2
    assert evaluate("a % b", {"a": 5, "b": 2}) == 1
    assert evaluate("a < b", {"a": 1, "b": 2}) is True
    assert evaluate("a <= b", {"a": 2, "b": 2}) is True
    assert evaluate("a > b", {"a": 3, "b": 2}) is True
    assert evaluate("a >= b", {"a": 2, "b": 2}) is True
    assert evaluate("a != b", {"a": 2, "b": 2}) is False
    assert evaluate("a not in items", {"a": 9, "items": [1]}) is True
    assert evaluate("items[0]", {"items": [7, 8]}) == 7
    assert evaluate("[1, 2]", {}) == [1, 2]
    assert evaluate("(1, 2)", {}) == (1, 2)
    assert evaluate("a or b", {"a": False, "b": True}) is True
    assert evaluate("not a", {"a": False}) is True
    assert evaluate("+a", {"a": 4}) == 4


class _FakeAmount:
    minor = 100


class _FakeTerms:
    amount = _FakeAmount()


class _FakeTrade:
    terms = _FakeTerms()
    reserved_minor = 100


class _FakeDispute:
    reason_code = "x"
    claim = "y"


def test_malformed_arbitration_policy_rejected() -> None:
    from agent_deal.policy import PolicyArbiter

    for source in ("'not a dict'", "{'action': 'nope'}", "{'action': 'split', 'seller_bps': 'x'}"):
        arbiter = PolicyArbiter(source, "bad")
        with pytest.raises(PolicyDSLError):
            arbiter.resolve(_FakeTrade(), _FakeDispute(), [])
    arbiter = PolicyArbiter("{'action': 'release'}", "ok")
    decision = arbiter.resolve(_FakeTrade(), _FakeDispute(), [])
    assert decision.action.value == "release"
