"""A safe, dynamic policy DSL for verification and arbitration.

Policies are plain expressions ("``failures == 0 and amount_minor >= 1000``")
evaluated against a dictionary of context values.  They are compiled to an AST
and every node is checked against an allow-list before evaluation, so a policy
cannot import, call arbitrary functions, touch attributes, or read globals.  A
malicious policy fails at registration time, not at trade time.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Mapping
from typing import Any

from agent_deal.errors import PolicyContractError
from agent_deal.models.enums import ArbitrationAction
from agent_deal.policies.protocol import ArbitrationDecision, VerificationResult

__all__ = ["PolicyDSLError", "PolicyEngine", "evaluate"]

_ALLOWED_NODES: tuple[type[ast.AST], ...] = (
    ast.Expression,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.IfExp,
    ast.Subscript,
    ast.List,
    ast.Tuple,
    ast.Dict,
    ast.Call,
    ast.And,
    ast.Or,
    ast.Not,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.FloorDiv,
    ast.Mod,
    ast.USub,
    ast.UAdd,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.In,
    ast.NotIn,
)

_ALLOWED_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "len": len,
    "min": min,
    "max": max,
    "abs": abs,
    "int": int,
    "str": str,
    "float": float,
    "bool": bool,
    "round": round,
    "sum": sum,
    "sorted": sorted,
}


class PolicyDSLError(PolicyContractError):
    """The policy source uses syntax the sandbox refuses."""


def _check(source: str) -> ast.Expression:
    try:
        tree = ast.parse(source, mode="eval")
    except SyntaxError as exc:
        raise PolicyDSLError(f"policy is not a valid expression: {exc}") from exc
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise PolicyDSLError(f"policy uses a disallowed construct: {type(node).__name__}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_FUNCTIONS:
                raise PolicyDSLError("policy may only call whitelisted pure functions")
            if node.keywords or any(isinstance(arg, ast.Starred) for arg in node.args):
                raise PolicyDSLError("policy calls cannot use keyword or starred arguments")
        if isinstance(node, ast.Dict) and any(key is None for key in node.keys):
            raise PolicyDSLError("policy dicts cannot use ** unpacking")
    return tree


def _eval(node: ast.AST, env: Mapping[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in env:
            raise PolicyDSLError(f"policy referenced unknown name {node.id!r}")
        return env[node.id]
    if isinstance(node, ast.BinOp):
        return _binop(node.op, _eval(node.left, env), _eval(node.right, env))
    if isinstance(node, ast.UnaryOp):
        value = _eval(node.operand, env)
        if isinstance(node.op, ast.Not):
            return not value
        return -value if isinstance(node.op, ast.USub) else +value
    if isinstance(node, ast.BoolOp):
        values = [_eval(value, env) for value in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.Compare):
        left = _eval(node.left, env)
        for op, comparator in zip(node.ops, node.comparators, strict=True):
            right = _eval(comparator, env)
            if not _compare(op, left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.IfExp):
        return _eval(node.body if _eval(node.test, env) else node.orelse, env)
    if isinstance(node, ast.Subscript):
        return _eval(node.value, env)[_eval(node.slice, env)]
    if isinstance(node, ast.List):
        return [_eval(value, env) for value in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval(value, env) for value in node.elts)
    if isinstance(node, ast.Dict):
        result: dict[Any, Any] = {}
        for key, value in zip(node.keys, node.values, strict=True):
            if key is None:  # pragma: no cover - rejected by _check
                raise PolicyDSLError("policy dicts cannot use ** unpacking")
            result[_eval(key, env)] = _eval(value, env)
        return result
    if isinstance(node, ast.Call):
        func = node.func
        assert isinstance(func, ast.Name)  # guaranteed by _check
        return _ALLOWED_FUNCTIONS[func.id](*[_eval(arg, env) for arg in node.args])
    raise PolicyDSLError(f"policy cannot evaluate {type(node).__name__}")  # pragma: no cover


def _binop(op: ast.operator, left: Any, right: Any) -> Any:
    if isinstance(op, ast.Add):
        return left + right
    if isinstance(op, ast.Sub):
        return left - right
    if isinstance(op, ast.Mult):
        return left * right
    if isinstance(op, ast.FloorDiv):
        return left // right
    if isinstance(op, ast.Mod):
        return left % right
    raise PolicyDSLError(f"unsupported operator {type(op).__name__}")  # pragma: no cover


def _compare(op: ast.cmpop, left: Any, right: Any) -> bool:
    if isinstance(op, ast.Eq):
        return bool(left == right)
    if isinstance(op, ast.NotEq):
        return bool(left != right)
    if isinstance(op, ast.Lt):
        return bool(left < right)
    if isinstance(op, ast.LtE):
        return bool(left <= right)
    if isinstance(op, ast.Gt):
        return bool(left > right)
    if isinstance(op, ast.GtE):
        return bool(left >= right)
    if isinstance(op, ast.In):
        return bool(left in right)
    if isinstance(op, ast.NotIn):
        return bool(left not in right)
    raise PolicyDSLError(f"unsupported comparison {type(op).__name__}")  # pragma: no cover


def evaluate(source: str, env: Mapping[str, Any]) -> Any:
    """Evaluate a policy expression against ``env`` (no side effects)."""
    tree = _check(source)
    return _eval(tree.body, env)


def _verification_env(trade: Any, delivery: Any, evidence: Any) -> dict[str, Any]:
    return {
        "amount_minor": getattr(trade.terms.amount, "minor", 0),
        "reserved_minor": getattr(trade, "reserved_minor", 0),
        "evidence_count": len(evidence),
        "artifact_count": len(getattr(delivery, "artifacts", ())),
        "manifest_sha256": getattr(delivery, "manifest_sha256", ""),
        "summary": getattr(delivery, "summary", ""),
    }


def _arbitration_env(trade: Any, dispute: Any, evidence: Any) -> dict[str, Any]:
    env = _verification_env(trade, getattr(trade, "delivery", None), evidence)
    env.update(
        {
            "reason_code": getattr(dispute, "reason_code", ""),
            "claim": getattr(dispute, "claim", ""),
            "evidence_count": len(evidence),
        }
    )
    return env


class PolicyPredicate:
    """Adapter: a policy expression behaves as a ``VerificationPredicate``."""

    name = "policy.dsl"
    version = "1.0.0"

    def __init__(self, source: str, label: str) -> None:
        _check(source)
        self._source = source
        self._label = label

    def verify(self, trade: Any, delivery: Any, evidence: Any) -> VerificationResult:
        passed = bool(evaluate(self._source, _verification_env(trade, delivery, evidence)))
        return VerificationResult(
            passed=passed,
            reason=f"policy {self._label}: {'passed' if passed else 'failed'}",
            evidence_refs=(),
            metadata={"policy": self._label},
        )


class PolicyArbiter:
    """Adapter: a policy dict-expression behaves as an ``Arbiter``."""

    name = "policy.dsl"
    version = "1.0.0"

    def __init__(self, source: str, label: str) -> None:
        _check(source)
        self._source = source
        self._label = label

    def resolve(self, trade: Any, dispute: Any, evidence: Any) -> ArbitrationDecision:
        decision = evaluate(self._source, _arbitration_env(trade, dispute, evidence))
        if not isinstance(decision, dict) or "action" not in decision:
            raise PolicyDSLError("arbitration policy must evaluate to {'action': ...}")
        try:
            action = ArbitrationAction(decision["action"])
        except ValueError as exc:
            raise PolicyDSLError(f"unknown arbitration action {decision['action']!r}") from exc
        seller_bps = decision.get("seller_bps")
        if seller_bps is not None and not isinstance(seller_bps, int):
            raise PolicyDSLError("seller_bps must be an int or None")
        return ArbitrationDecision(
            action=action,
            seller_bps=seller_bps,
            reason=str(decision.get("reason", f"policy {self._label}")),
        )


class PolicyEngine:
    """Registry of verification / arbitration policies, versioned per trade."""

    def __init__(self) -> None:
        self._verifications: dict[str, PolicyPredicate] = {}
        self._arbitrations: dict[str, PolicyArbiter] = {}

    def register_verification(self, name: str, source: str) -> PolicyPredicate:
        predicate = PolicyPredicate(source, name)
        self._verifications[name] = predicate
        return predicate

    def register_arbitration(self, name: str, source: str) -> PolicyArbiter:
        arbiter = PolicyArbiter(source, name)
        self._arbitrations[name] = arbiter
        return arbiter

    def verification(self, name: str) -> PolicyPredicate:
        if name not in self._verifications:
            raise PolicyDSLError(f"no verification policy registered as {name!r}")
        return self._verifications[name]

    def arbitration(self, name: str) -> PolicyArbiter:
        if name not in self._arbitrations:
            raise PolicyDSLError(f"no arbitration policy registered as {name!r}")
        return self._arbitrations[name]

    def names(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return tuple(self._verifications), tuple(self._arbitrations)
