"""Controlled AST expression evaluator for Lorebook MVU conditions (strictly NO eval/exec).

Permits only deterministic comparisons, boolean logic, basic arithmetic, container membership,
and flat variable lookups from the active workspace's MVU variable map.
"""

from __future__ import annotations

import ast
import operator
from collections.abc import Callable, Mapping
from typing import Any

MAX_EXPR_LENGTH = 256
MAX_AST_NODES = 64
MAX_AST_DEPTH = 16

_FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "open",
        "input",
        "print",
        "globals",
        "locals",
        "vars",
        "dir",
        "getattr",
        "setattr",
        "delattr",
        "hasattr",
        "type",
        "object",
        "super",
        "breakpoint",
        "builtins",
        "__builtins__",
        "__import__",
        "__loader__",
        "__spec__",
        "__name__",
        "__file__",
        "__class__",
        "__subclasses__",
        "__mro__",
        "__bases__",
        "__globals__",
        "__dict__",
    }
)

_ALLOWED_BINOPS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
}

_ALLOWED_CMPOPS: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}


class UnsafeConditionError(ValueError):
    """Raised when a condition expression uses forbidden syntax, calls, attributes, or names."""


def _validate_ast_tree(tree: ast.AST) -> None:
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_AST_NODES:
        raise UnsafeConditionError(
            f"Condition expression exceeds AST node cap ({len(nodes)} > {MAX_AST_NODES})."
        )

    for node in nodes:
        if isinstance(
            node,
            (
                ast.Expression,
                ast.BoolOp,
                ast.And,
                ast.Or,
                ast.UnaryOp,
                ast.Not,
                ast.UAdd,
                ast.USub,
                ast.Compare,
                ast.Eq,
                ast.NotEq,
                ast.Lt,
                ast.LtE,
                ast.Gt,
                ast.GtE,
                ast.In,
                ast.NotIn,
                ast.BinOp,
                ast.Add,
                ast.Sub,
                ast.Mult,
                ast.Div,
                ast.Mod,
                ast.List,
                ast.Tuple,
                ast.Set,
                ast.Load,
                ast.Subscript,
            ),
        ):
            continue
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, (str, int, float, bool, type(None))):
                raise UnsafeConditionError(
                    f"Unsupported literal constant type: {type(node.value).__name__}."
                )
            continue
        if isinstance(node, ast.Name):
            ident = node.id
            if ident.startswith("_") or "__" in ident or ident in _FORBIDDEN_NAMES:
                raise UnsafeConditionError(f"Forbidden identifier in condition: {ident!r}.")
            continue
        raise UnsafeConditionError(
            f"Forbidden AST construct in condition: {type(node).__name__}."
        )


def parse_safe_condition(expr: str) -> ast.Expression:
    """Parse and strictly validate a Lorebook condition expression AST."""
    if not isinstance(expr, str) or not expr.strip():
        raise UnsafeConditionError("Condition expression must be a non-empty string.")
    cleaned = expr.strip()
    if len(cleaned) > MAX_EXPR_LENGTH:
        raise UnsafeConditionError(
            f"Condition expression exceeds {MAX_EXPR_LENGTH} character safety limit."
        )
    if ";" in cleaned or "\n" in cleaned or "\r" in cleaned:
        raise UnsafeConditionError("Multi-statement or newline expressions are forbidden.")
    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError as exc:
        raise UnsafeConditionError(f"Invalid condition syntax: {exc.msg}") from exc
    _validate_ast_tree(tree)
    return tree


def _eval_node(node: ast.AST, variables: Mapping[str, Any], depth: int) -> Any:
    if depth > MAX_AST_DEPTH:
        raise UnsafeConditionError("Condition expression exceeds nesting depth limit.")

    if isinstance(node, ast.Expression):
        return _eval_node(node.body, variables, depth + 1)

    if isinstance(node, ast.Constant):
        return node.value

    if isinstance(node, ast.Name):
        return variables.get(node.id)

    if isinstance(node, ast.List):
        if len(node.elts) > 32:
            raise UnsafeConditionError("Literal list in condition exceeds 32 items.")
        return [_eval_node(el, variables, depth + 1) for el in node.elts]

    if isinstance(node, ast.Tuple):
        if len(node.elts) > 32:
            raise UnsafeConditionError("Literal tuple in condition exceeds 32 items.")
        return tuple(_eval_node(el, variables, depth + 1) for el in node.elts)

    if isinstance(node, ast.Set):
        if len(node.elts) > 32:
            raise UnsafeConditionError("Literal set in condition exceeds 32 items.")
        return {_eval_node(el, variables, depth + 1) for el in node.elts}

    if isinstance(node, ast.Subscript):
        container = _eval_node(node.value, variables, depth + 1)
        key = _eval_node(node.slice, variables, depth + 1)
        if isinstance(key, str) and (key.startswith("_") or "__" in key):
            raise UnsafeConditionError(f"Forbidden subscript key: {key!r}.")
        if isinstance(container, Mapping):
            return container.get(key)
        if (
            isinstance(container, (list, tuple))
            and isinstance(key, int)
            and not isinstance(key, bool)
        ):
            if -len(container) <= key < len(container):
                return container[key]
            return None
        return None

    if isinstance(node, ast.UnaryOp):
        val = _eval_node(node.operand, variables, depth + 1)
        if isinstance(node.op, ast.Not):
            return not bool(val)
        if isinstance(node.op, ast.UAdd):
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                return 0
            return +val
        if isinstance(node.op, ast.USub):
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                return 0
            return -val
        raise UnsafeConditionError(f"Disallowed unary op: {type(node.op).__name__}")

    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            result: Any = True
            for val_node in node.values:
                result = _eval_node(val_node, variables, depth + 1)
                if not result:
                    return False
            return bool(result)
        if isinstance(node.op, ast.Or):
            return any(
                _eval_node(val_node, variables, depth + 1) for val_node in node.values
            )
        raise UnsafeConditionError(f"Disallowed bool op: {type(node.op).__name__}")

    if isinstance(node, ast.BinOp):
        op_fn = _ALLOWED_BINOPS.get(type(node.op))
        if op_fn is None:
            raise UnsafeConditionError(f"Disallowed binary op: {type(node.op).__name__}")
        left = _eval_node(node.left, variables, depth + 1)
        right = _eval_node(node.right, variables, depth + 1)
        if isinstance(left, bool) or isinstance(right, bool):
            return None
        if not isinstance(left, (int, float)) or not isinstance(right, (int, float)):
            return None
        if isinstance(node.op, (ast.Div, ast.Mod)) and right == 0:
            return None
        return op_fn(left, right)

    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, variables, depth + 1)
        for op_node, comp_node in zip(node.ops, node.comparators, strict=True):
            op_fn = _ALLOWED_CMPOPS.get(type(op_node))
            if op_fn is None:
                raise UnsafeConditionError(f"Disallowed comparison op: {type(op_node).__name__}")
            right = _eval_node(comp_node, variables, depth + 1)
            try:
                if isinstance(op_node, (ast.In, ast.NotIn)):
                    if not isinstance(right, (list, tuple, set, str, Mapping)):
                        return False
                    matched = op_fn(left, right)
                else:
                    matched = op_fn(left, right)
            except TypeError:
                return False
            if not matched:
                return False
            left = right
        return True

    raise UnsafeConditionError(f"Forbidden AST node: {type(node).__name__}.")


def evaluate_condition(expr: str, variables: Mapping[str, Any]) -> bool:
    """Safely evaluate a controlled boolean condition expression over `variables`.

    Raises `UnsafeConditionError` on any injection or escape attempt (zero `eval()`/`exec()`).
    """
    tree = parse_safe_condition(expr)
    return bool(_eval_node(tree, variables, depth=0))
