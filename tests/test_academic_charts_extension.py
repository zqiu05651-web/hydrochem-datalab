"""学术图件（论文用）WQChartPy 可插拔扩展的契约测试。

覆盖：
- 扩展检测三态（absent / venv_missing / ready）；
- profiles → 扩展输入 CSV 的形状契约（列序、数值来源、缺失留空不填数）；
- 扩展未就绪时 run_charts 如实失败、不伪造产物；
- 结果页区块在无扩展 / 假就绪两种状态下的 AppTest 冒烟渲染；
- 在 wqtest 独立 venv 中真实运行 charts.py（Piper/Gibbs/Schoeller），
  产物文件齐全且均 >10KB（该 venv 不存在时跳过）。
"""
from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]          # src/
UI = ROOT / "app" / "interface"
GOAL = ROOT.parent                                   # goals/hydrochem/
sys.path[:0] = [str(UI)]

import academic_charts_ext as ace  # noqa: E402

PROFILES = [
    {"sample_id": "GW-01", "mg": {"Na": 18.0, "K": 2.1, "Ca": 82.0, "Mg": 24.0,
                                  "Cl": 22.0, "SO4": 45.0, "HCO3": 305.0,
                                  "NO3": 5.2, "TDS": 512.0, "EC": 780.0, "pH": 7.4}},
    {"sample_id": "SW-01", "mg": {"Na": 12.0, "K": 1.8, "Ca": 38.0, "Mg": 9.0,
                                  "Cl": 15.0, "SO4": 28.0, "HCO3": 150.0,
                                  "TDS": 268.0}},
]


def _make_ext(app_home: Path, *, venv: bool) -> Path:
    ext = app_home / "extensions" / "academic_charts"
    ext.mkdir(parents=True)
    (ext / "extension.json").write_text(
        json.dumps({"name": "academic_charts", "version": "1.0.0",
                    "display_name": "学术图件（论文用）", "entry": "charts.py"}),
        encoding="utf-8")
    (ext / "charts.py").write_text("# stub\n", encoding="utf-8")
    if venv:
        py = ext / ".venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        py.write_text("", encoding="utf-8")
    return ext


# ---------------------------------------------------------------- 检测三态

def test_detect_absent(tmp_path):
    state = ace.detect_extension(tmp_path)
    assert state["status"] == "absent"
    assert state["python"] is None


def test_detect_venv_missing(tmp_path):
    _make_ext(tmp_path, venv=False)
    state = ace.detect_extension(tmp_path)
    assert state["status"] == "venv_missing"
    assert state["meta"]["version"] == "1.0.0"


def test_detect_ready(tmp_path):
    ext = _make_ext(tmp_path, venv=True)
    state = ace.detect_extension(tmp_path)
    assert state["status"] == "ready"
    assert state["python"] == ext / ".venv" / "bin" / "python"


# ---------------------------------------------------------------- CSV 契约

def test_profiles_csv_shape_and_values():
    rows = list(csv.reader(io.StringIO(
        ace.samples_csv_bytes(PROFILES).decode("utf-8-sig"))))
    assert rows[0] == ace.CSV_COLUMNS
    assert len(rows) == 3
    gw = dict(zip(ace.CSV_COLUMNS, rows[1]))
    assert gw["Sample"] == "GW-01"
    assert float(gw["Ca"]) == 82.0 and float(gw["HCO3"]) == 305.0
    assert float(gw["TDS"]) == 512.0 and float(gw["pH"]) == 7.4
    sw = dict(zip(ace.CSV_COLUMNS, rows[2]))
    # 缺失离子留空，交给 charts.py 按契约处理，前端不擅自填数
    assert sw["NO3"] == "" and sw["EC"] == "" and sw["pH"] == ""


def test_run_charts_honest_failure_without_extension(tmp_path):
    result = ace.run_charts(tmp_path, PROFILES, ["piper"])
    assert result["ok"] is False
    assert result["files"] == {}
    assert result["failures"]  # 如实报告，不伪造产物


# ---------------------------------------------------------------- AppTest 冒烟

def _run_block_apptest(tmp_path, app_home: Path):
    from streamlit.testing.v1 import AppTest

    script = tmp_path / "block_app.py"
    script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(UI)!r})\n"
        "from pathlib import Path\n"
        "from academic_charts_ext import render_academic_charts_block\n"
        f"profiles = {PROFILES!r}\n"
        f"render_academic_charts_block(profiles, app_home=Path({str(app_home)!r}),"
        " state_key='smoke')\n",
        encoding="utf-8")
    at = AppTest.from_file(str(script), default_timeout=60)
    at.run()
    return at


def test_block_renders_without_extension(tmp_path):
    at = _run_block_apptest(tmp_path, tmp_path / "nohome")
    assert not at.exception
    assert len(at.download_button) >= 1  # 无扩展时仍提供 CSV 数据包
    assert any("未检测到学术图件扩展" in i.value for i in at.info)


def test_block_renders_ready_state(tmp_path):
    home = tmp_path / "home"
    _make_ext(home, venv=True)
    at = _run_block_apptest(tmp_path, home)
    assert not at.exception
    assert any("已就绪" in s.value for s in at.success)
    assert len(at.multiselect) == 1
    assert set(at.multiselect[0].value) == {"piper", "gibbs"}  # 默认图种


# ---------------------------------------------------------------- 真实渲染

WQTEST_PY = GOAL / "hidden_files" / "wqtest" / "bin" / "python"
CHARTS_PY = ROOT / "extensions" / "academic_charts" / "charts.py"


@pytest.mark.skipif(not WQTEST_PY.is_file(), reason="wqtest venv 不存在")
def test_charts_py_real_run_in_wqtest_venv(tmp_path):
    csv_path = tmp_path / "samples.csv"
    csv_path.write_bytes(ace.samples_csv_bytes(PROFILES))
    out_dir = tmp_path / "out"
    proc = subprocess.run(
        [str(WQTEST_PY), str(CHARTS_PY), "--input", str(csv_path),
         "--out", str(out_dir), "--charts", "piper,gibbs,schoeller"],
        capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stderr[-2000:]
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["failures"] == []
    produced = manifest["produced"]
    assert {p["chart"] for p in produced} == {"piper", "gibbs", "schoeller"}
    assert {p["format"] for p in produced} == {"pdf", "svg", "png"}
    for item in produced:
        f = out_dir / item["file"]
        assert f.is_file() and f.stat().st_size > 10 * 1024, item
    assert (out_dir / "meq_percent.csv").is_file()
