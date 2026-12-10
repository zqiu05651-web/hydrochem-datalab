"""v4.3 数据保存位置设置契约测试：默认解析不变、自定义根目录解析与
自动建夹、恢复默认、tkinter 对话框回退不抛异常。全部在临时目录内完成，
不触碰真实偏好文件与真实项目目录。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "app" / "interface"
BACKEND = ROOT / "app" / "hydrochem_datalab"
sys.path[:0] = [str(UI), str(BACKEND)]

import workspace_ui  # noqa: E402


@pytest.fixture()
def isolated_prefs(monkeypatch, tmp_path):
    """把偏好文件指向临时目录，并登记 PROJECTS/EXPORTS 以便测试后复位。"""
    prefs = tmp_path / "local_preferences.json"
    monkeypatch.setattr(workspace_ui, "PREFERENCES", prefs)
    monkeypatch.setattr(workspace_ui, "PROJECTS", workspace_ui.PROJECTS)
    monkeypatch.setattr(workspace_ui, "EXPORTS", workspace_ui.EXPORTS)
    return prefs


def test_default_resolution_matches_legacy(isolated_prefs):
    # 未设置过：解析结果与 v4.3 之前的写死默认完全一致
    assert workspace_ui.get_data_root() is None
    projects, exports = workspace_ui.resolve_data_dirs()
    assert projects == workspace_ui.DEFAULT_PROJECTS
    assert exports == workspace_ui.DEFAULT_EXPORTS
    assert projects == Path.home() / "Documents" / "Codex" / "HydroChemProjects"
    assert exports == Path.home() / "Documents" / "Codex" / "HydroChemExports"
    # apply 在未设置时不触碰全局量
    before = (workspace_ui.PROJECTS, workspace_ui.EXPORTS)
    workspace_ui.apply_data_root()
    assert (workspace_ui.PROJECTS, workspace_ui.EXPORTS) == before


def test_custom_root_resolution_creation_and_persistence(isolated_prefs, tmp_path):
    parent = tmp_path / "chosen"
    root = workspace_ui.set_data_root(parent)
    assert root == parent / "HydroChem数据"
    # 总文件夹与两个子目录被自动创建
    assert (root / "项目").is_dir()
    assert (root / "导出").is_dir()
    # 解析指向 <根>/项目、<根>/导出，且全局量立即生效
    projects, exports = workspace_ui.resolve_data_dirs()
    assert projects == root / "项目"
    assert exports == root / "导出"
    assert workspace_ui.PROJECTS == root / "项目"
    assert workspace_ui.EXPORTS == root / "导出"
    # 设置被持久化到偏好文件
    saved = json.loads(isolated_prefs.read_text(encoding="utf-8"))
    assert saved["data_root"] == str(root)
    assert workspace_ui.get_data_root() == root


def test_clear_data_root_restores_default(isolated_prefs, tmp_path):
    workspace_ui.set_data_root(tmp_path / "chosen")
    workspace_ui.clear_data_root()
    assert workspace_ui.get_data_root() is None
    projects, exports = workspace_ui.resolve_data_dirs()
    assert projects == workspace_ui.DEFAULT_PROJECTS
    assert exports == workspace_ui.DEFAULT_EXPORTS
    assert workspace_ui.PROJECTS == workspace_ui.DEFAULT_PROJECTS
    assert workspace_ui.EXPORTS == workspace_ui.DEFAULT_EXPORTS
    saved = json.loads(isolated_prefs.read_text(encoding="utf-8"))
    assert "data_root" not in saved


def test_set_data_root_rejects_empty_and_unwritable(isolated_prefs, tmp_path):
    with pytest.raises(Exception):
        workspace_ui.set_data_root("")
    with pytest.raises(Exception):
        workspace_ui.set_data_root(None)
    a_file = tmp_path / "not_a_dir"
    a_file.write_text("x", encoding="utf-8")
    with pytest.raises(Exception):
        workspace_ui.set_data_root(a_file)
    # 失败后设置不被改动
    assert workspace_ui.get_data_root() is None


def test_pick_folder_dialog_falls_back_without_exception():
    # 无显示环境（CI/无头）下：tkinter 缺失或 Tk 初始化失败都应静默返回 None
    assert workspace_ui.pick_folder_dialog() is None
