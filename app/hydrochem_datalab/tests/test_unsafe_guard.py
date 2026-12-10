"""AST 守护：生产代码不得引用任何 unsafe_ 前缀函数（仅允许其定义）。"""

from __future__ import annotations

import ast
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = [PROJECT_ROOT / "core", PROJECT_ROOT / "pages"]


def _production_files():
    for directory in SCAN_DIRS:
        if not directory.exists():
            continue
        for path in sorted(directory.rglob("*.py")):
            yield path


def _unsafe_references(tree: ast.AST):
    offenders = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id.startswith("unsafe_"):
            offenders.append((node.lineno, node.id))
        elif isinstance(node, ast.Attribute) and node.attr.startswith("unsafe_"):
            offenders.append((node.lineno, node.attr))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[-1].startswith("unsafe_"):
                    offenders.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name.startswith("unsafe_"):
                    offenders.append((node.lineno, alias.name))
    return offenders


def test_no_production_references_to_unsafe_functions():
    violations = []
    for path in _production_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for lineno, name in _unsafe_references(tree):
            violations.append(f"{path.relative_to(PROJECT_ROOT)}:{lineno} 引用 {name}")
    assert not violations, "生产代码不得引用 unsafe_ 函数：\n" + "\n".join(violations)


def test_unsafe_entry_is_defined_exactly_once():
    definitions = []
    for path in _production_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
                "unsafe_"
            ):
                definitions.append((path.relative_to(PROJECT_ROOT).as_posix(), node.name))
    assert definitions == [("core/consistency.py", "unsafe_compute_cbe_for_tests")]


def test_tests_directory_is_not_scanned():
    # 守护测试自身只扫描 core/ 与 pages/，不得把 tests/ 里的正常使用误判为违规
    assert all("tests" not in path.parts for path in _production_files())