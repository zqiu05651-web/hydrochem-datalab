"""r4.1 热修复契约测试：扩展目录必须相对「程序根目录」解析，
不受入口脚本数据主目录改写的影响。

根因（真机诊断证实）：app/launch.py 启动时恒设置环境变量
HYDROCHEM_DATA_HOME（默认 %LOCALAPPDATA%\\HydroChem\\stage_delivery_20261203），
app/interface/app_workspace.py 据此把 workspace_ui.APP_HOME 改写为数据
主目录。r4 的两个扩展区块（学术图件 / PHREEQC SI）把 APP_HOME 传给
detect_extension，于是永远在数据主目录下找 extensions/ 并报告 absent，
即便 src/extensions 已正确就位。

修复：workspace_ui 新增恒定常量 PROGRAM_HOME（= 本文件 parents[2]，
即程序根目录），仅两个扩展调用点改传 PROGRAM_HOME；其余 APP_HOME
用途（偏好、inputs、项目、导出）是数据，继续跟随改写，不受影响。

最终版更新（2026-12-08）：两个扩展区块已移出 workspace_ui、进入
独立页面（pages/10_学术图件.py、pages/11_饱和指数SI.py），各页以
自身文件位置推导同一 PROGRAM_HOME 并传给渲染函数。AST 契约随之
更新：workspace_ui 内不得再有这两个渲染函数的调用；两个页面各恰好
一个调用点且 app_home 必须是 PROGRAM_HOME。属预期连带修改，交付
报告中披露。

覆盖：
- PROGRAM_HOME 常量定义与 APP_HOME 同源（同一表达式、导入时相等）；
- AST 契约：扩展渲染调用点只存在于两个扩展页面内，app_home 关键字
  必须是 PROGRAM_HOME；
- 运行时模拟入口改写（monkeypatch APP_HOME 等为临时数据主目录）后，
  PROGRAM_HOME 纹丝不动；对被改写的 APP_HOME 检测两扩展均为 absent
  （复现原 bug 条件），对 PROGRAM_HOME 检测则能找到随包扩展；
- 临时程序根目录下放夹具扩展时，以（被指向该根的）PROGRAM_HOME 检测
  两扩展均为 ready。
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # src/
UI = ROOT / "app" / "interface"
BACKEND = ROOT / "app" / "hydrochem_datalab"
sys.path[:0] = [str(UI), str(BACKEND)]

import workspace_ui  # noqa: E402
import academic_charts_ext as ace  # noqa: E402
import phreeqc_si_ext as pse  # noqa: E402

RENDER_FUNCS = ("render_academic_charts_block", "render_phreeqc_si_block")


# ---------------------------------------------------------------- 常量同源

def test_program_home_is_program_root():
    expected = Path(workspace_ui.__file__).resolve().parents[2]
    assert workspace_ui.PROGRAM_HOME == expected
    # 测试进程未经入口脚本改写时，两者起点相同；分歧只发生在运行时改写后
    assert workspace_ui.PROGRAM_HOME == workspace_ui.APP_HOME


def test_program_home_definition_matches_app_home_expression():
    tree = ast.parse(Path(workspace_ui.__file__).read_text(encoding="utf-8"))
    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) \
                and node.targets[0].id in ("APP_HOME", "PROGRAM_HOME"):
            values[node.targets[0].id] = ast.dump(node.value)
    assert set(values) == {"APP_HOME", "PROGRAM_HOME"}
    assert values["PROGRAM_HOME"] == values["APP_HOME"]


# ---------------------------------------------------------------- 调用点契约

def _render_calls_in(path: Path) -> list[ast.Call]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else \
                getattr(func, "attr", None)
            if name in RENDER_FUNCS:
                calls.append(node)
    return calls


def test_extension_call_sites_pass_program_home():
    # 最终版：workspace_ui（结果页）内不得再有扩展渲染调用（已移出）
    assert _render_calls_in(Path(workspace_ui.__file__)) == []
    # 两个扩展页面各恰好一个调用点，app_home 必须是 PROGRAM_HOME
    pages = UI / "pages"
    for page_name, func_name in (("10_学术图件.py", "render_academic_charts_block"),
                                 ("11_饱和指数SI.py", "render_phreeqc_si_block")):
        calls = _render_calls_in(pages / page_name)
        assert len(calls) == 1, page_name
        call = calls[0]
        func = call.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
        assert name == func_name
        kwargs = {kw.arg: kw.value for kw in call.keywords}
        assert "app_home" in kwargs
        assert isinstance(kwargs["app_home"], ast.Name)
        assert kwargs["app_home"].id == "PROGRAM_HOME"


# ---------------------------------------------------------------- 运行时改写

def _simulate_entry_override(monkeypatch, data_home: Path) -> None:
    """复刻 app_workspace.py 第 14–23 行的改写（数据主目录接管）。"""
    data_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(workspace_ui, "APP_HOME", data_home)
    monkeypatch.setattr(workspace_ui, "PREFERENCES",
                        data_home / "local_preferences.json")
    monkeypatch.setattr(workspace_ui, "PROJECTS", data_home / "projects")
    monkeypatch.setattr(workspace_ui, "EXPORTS", data_home / "exports")
    monkeypatch.setattr(workspace_ui, "DEFAULT_PROJECTS",
                        data_home / "projects")
    monkeypatch.setattr(workspace_ui, "DEFAULT_EXPORTS",
                        data_home / "exports")


def test_data_home_override_does_not_move_program_home(monkeypatch, tmp_path):
    program_root = Path(workspace_ui.__file__).resolve().parents[2]
    _simulate_entry_override(monkeypatch, tmp_path / "data_home")
    # 数据侧全局量已被接管（改写本身是预期行为，不在本修复范围）
    assert workspace_ui.APP_HOME == tmp_path / "data_home"
    # 程序根目录纹丝不动
    assert workspace_ui.PROGRAM_HOME == program_root


def test_detection_routes_around_override(monkeypatch, tmp_path):
    _simulate_entry_override(monkeypatch, tmp_path / "data_home")
    # 原 bug 条件复现：对数据主目录检测，两扩展都 absent
    assert pse.detect_extension(workspace_ui.APP_HOME)["status"] == "absent"
    assert ace.detect_extension(workspace_ui.APP_HOME)["status"] == "absent"
    # 修复后的路径：对程序根目录检测，随包扩展必须被找到
    si = pse.detect_extension(workspace_ui.PROGRAM_HOME)
    assert si["status"] == "ready"          # exe + dat 随包附带，应俱全
    charts = ace.detect_extension(workspace_ui.PROGRAM_HOME)
    assert charts["status"] != "absent"     # 目录与元数据在位（venv 视环境）


# ---------------------------------------------------------------- 临时程序根

def _make_charts_ext(app_home: Path) -> Path:
    ext = app_home / "extensions" / "academic_charts"
    ext.mkdir(parents=True)
    (ext / "extension.json").write_text(
        json.dumps({"name": "academic_charts", "version": "1.0.0",
                    "display_name": "学术图件（论文用）", "entry": "charts.py"}),
        encoding="utf-8")
    (ext / "charts.py").write_text("# stub\n", encoding="utf-8")
    py = ext / ".venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("", encoding="utf-8")
    return ext


def _make_si_ext(app_home: Path) -> Path:
    ext = app_home / "extensions" / "phreeqc_si"
    ext.mkdir(parents=True)
    (ext / "extension.json").write_text(
        json.dumps({"name": "phreeqc_si", "version": "1.0.0",
                    "display_name": "饱和指数 SI（PHREEQC）",
                    "entry": "run_si.py"}), encoding="utf-8")
    (ext / "run_si.py").write_text("# stub\n", encoding="utf-8")
    (ext / "bin").mkdir()
    (ext / "bin" / "phreeqc.exe").write_bytes(b"MZ-stub")
    (ext / "database").mkdir()
    (ext / "database" / "phreeqc.dat").write_text("# stub\n", encoding="utf-8")
    return ext


def test_detect_fixture_extensions_under_temp_program_root(
        monkeypatch, tmp_path):
    program_root = tmp_path / "program"
    _make_charts_ext(program_root)
    _make_si_ext(program_root)
    # 把模块常量指向这个临时程序根（等价于软件部署在该根目录时）
    monkeypatch.setattr(workspace_ui, "PROGRAM_HOME", program_root)
    assert ace.detect_extension(workspace_ui.PROGRAM_HOME)["status"] == "ready"
    assert pse.detect_extension(workspace_ui.PROGRAM_HOME)["status"] == "ready"
