"""Steering plans work; it never takes authority. Jev is gone and stays gone."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "verdell"
STEERING = SRC / "steering"


def _code(path: Path) -> str:
    """A module's code with its docstrings dropped, so a comment about a thing is not mistaken for using it."""
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)) and node.body \
                and isinstance(node.body[0], ast.Expr) and isinstance(getattr(node.body[0], "value", None), ast.Constant):
            node.body = node.body[1:] or [ast.Pass()]
    return ast.unparse(tree)


def test_steering_chooses_among_configured_roles_and_never_a_route():
    """Invariant I3 holds: a plan names a configured role; the resolver and route store stay out of steering."""
    for path in sorted(STEERING.rglob("*.py")):
        code = _code(path)
        for authority in ("route_resolver", ".resolve(", "RouteStore", "set_policy", ".assign(", "model_choice"):
            assert authority not in code, f"{path.name} uses {authority}"
    plan = _code(STEERING / "plan.py")
    assert "ROLE_FOR = {LIGHT: 'worker', STANDARD: 'conversation', DEEP: 'reasoning'}" in plan


def test_steering_never_mutates_permissions_proof_or_canon():
    forbidden = ("run_proof", ".grant(", "canon.", "effective_policy", "ToolPolicy(", "update_turn(", "restore(",
                 "attention.resolve", "materials.give")
    for path in sorted(STEERING.rglob("*.py")):
        code = _code(path)
        for token in forbidden:
            assert token not in code, f"{path.name} uses {token}"


def test_no_jev_code_or_import_remains():
    offenders = [str(p.relative_to(ROOT)) for p in sorted(SRC.rglob("*"))
                 if p.is_file() and "__pycache__" not in p.parts and "jev" in str(p.relative_to(SRC)).lower()]
    offenders += [str(p.relative_to(ROOT)) for p in sorted(SRC.rglob("*.py"))
                  if "jev" in p.read_text().lower()]
    assert not offenders, offenders
