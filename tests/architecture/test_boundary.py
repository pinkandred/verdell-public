"""Architecture boundary: Verdell depends on Hermes through exactly one module, and never the reverse.

These tests read source files; they do not import Hermes.
"""

from __future__ import annotations

import ast
import json
import importlib.metadata
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "verdell"
BACKEND = SRC / "runtime" / "hermes_backend.py"
HERMES_CHECKOUT = Path(json.loads(importlib.metadata.distribution("hermes-agent").read_text("direct_url.json"))["url"]
                       .removeprefix("file://")).resolve()


def _hermes_top_level() -> set[str]:
    names = set((importlib.metadata.distribution("hermes-agent").read_text("top_level.txt") or "").split())
    assert {"run_agent", "model_tools", "tools", "agent", "hermes_state", "toolsets"} <= names, names
    return names


def _imported_roots(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(), filename=str(path))
    roots = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots += [(node.lineno, alias.name.split(".")[0]) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.append((node.lineno, node.module.split(".")[0]))
        elif (isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in
              ("import_module", "__import__") and node.args and isinstance(node.args[0], ast.Constant)
              and isinstance(node.args[0].value, str)):
            roots.append((node.lineno, node.args[0].value.split(".")[0]))
    return roots


def test_only_the_hermes_backend_imports_hermes():
    hermes = _hermes_top_level()
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        for lineno, root in _imported_roots(path):
            if root in hermes and path != BACKEND:
                offenders.append(f"{path.relative_to(ROOT)}:{lineno} imports {root}")
    assert not offenders, "Hermes imports outside runtime/hermes_backend.py:\n" + "\n".join(offenders)


def test_backend_actually_is_the_hermes_boundary():
    roots = {root for _, root in _imported_roots(BACKEND)}
    assert {"run_agent", "toolsets", "tools", "hermes_state", "model_tools"} <= roots


def test_hermes_plugin_uses_only_the_plugin_context():
    plugin = SRC / "runtime" / "hermes_plugin.py"
    roots = {root for _, root in _imported_roots(plugin)}
    assert not (roots & _hermes_top_level())


def test_only_compat_tests_import_hermes():
    hermes = _hermes_top_level()
    offenders = []
    for path in sorted((ROOT / "tests").rglob("*.py")):
        if "compat" in path.relative_to(ROOT / "tests").parts:
            continue
        offenders += [f"{path.relative_to(ROOT)}:{n} imports {r}" for n, r in _imported_roots(path) if r in hermes]
    assert not offenders, "\n".join(offenders)


def test_hermes_source_never_imports_verdell():
    assert (HERMES_CHECKOUT / "run_agent.py").exists(), HERMES_CHECKOUT
    pattern = re.compile(r"^\s*(from|import)\s+verdell\b", re.MULTILINE)
    offenders = []
    for path in HERMES_CHECKOUT.rglob("*.py"):
        parts = path.relative_to(HERMES_CHECKOUT).parts
        if parts[0] in {".venv", "node_modules", "docs", "website", "tests"} or "node_modules" in parts:
            continue
        try:
            if pattern.search(path.read_text(errors="ignore")):
                offenders.append(str(path))
        except OSError:
            continue
    assert not offenders, offenders


def test_collective_member_is_not_a_runtime_agent():
    tree = ast.parse((SRC / "collective.py").read_text())
    member = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "CollectiveMember")
    assert not member.bases, "CollectiveMember must not subclass anything (in particular not AIAgent)"
    fields = {n.target.id for n in member.body if isinstance(n, ast.AnnAssign)}
    assert not fields & {"agent", "client", "session", "session_id", "runtime", "provider_client"}


def test_no_hermes_product_semantics_in_verdell_api():
    banned = re.compile(r"\b(kanban|bot_mode|soul|peer_dm|hermes_profile|profile_name|a2a|turn_author)\b", re.IGNORECASE)
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                names.append(node.name)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names.append(node.target.id)
            elif isinstance(node, ast.arg):
                names.append(node.arg)
            offenders += [f"{path.relative_to(ROOT)}: {n}" for n in names if banned.search(n)]
    assert not offenders, offenders


def test_verdell_code_does_not_name_hermes_tools_outside_the_backend():
    hermes_tools = re.compile(r"[\"'](read_file|write_file|search_files|patch|terminal|delegate_task|execute_code)[\"']")
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        if path == BACKEND or "proof" in path.parts:  # simulation models play the model, which names runtime tools
            continue
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            if hermes_tools.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()}")
    assert not offenders, "\n".join(offenders)


def test_storage_tables_are_prefixed_and_versioned():
    allowed = ("coll_", "proj_", "route_", "exec_", "art_", "hand_", "rev_", "app_", "verdell_schema")
    for path in sorted(SRC.rglob("*.py")):
        text = path.read_text()
        for table in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", text):
            assert table.startswith(allowed), f"{path.name}: unprefixed table {table}"
        if "CREATE TABLE IF NOT EXISTS" in text and path.name != "storage.py":
            assert "_SCHEMA_VERSION" in text and "_MIGRATIONS" in text, path.name


def test_scanner_detects_every_import_form(tmp_path):
    sample = tmp_path / "sample.py"
    sample.write_text("import run_agent\nfrom tools.registry import registry\n"
                      "def f():\n    import hermes_state\n    importlib.import_module('model_tools')\n")
    roots = {root for _, root in _imported_roots(sample)}
    assert {"run_agent", "tools", "hermes_state", "model_tools"} <= roots
