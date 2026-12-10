"""结构性守护测试：core/ 不得依赖界面/绘图库（铁律 3）。

阶段5 的 Piper 图若需要 matplotlib，应放在 core 之外的绘图模块，
不能把绘图依赖带进计算内核。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
FORBIDDEN_UI_MODULES = {"streamlit", "plotly"}


def imported_top_level_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                modules.add(node.module.split(".")[0])
    return modules


@pytest.mark.parametrize(
    "path", sorted(CORE_DIR.glob("*.py")), ids=lambda p: p.name
)
def test_core_does_not_import_ui_libraries(path: Path):
    forbidden = imported_top_level_modules(path) & FORBIDDEN_UI_MODULES
    assert not forbidden, f"{path.name} 不应 import {sorted(forbidden)}"


def test_core_package_exists_and_has_modules():
    names = {p.name for p in CORE_DIR.glob("*.py")}
    assert "constants.py" in names
    assert "units.py" in names
    assert "cbe.py" in names