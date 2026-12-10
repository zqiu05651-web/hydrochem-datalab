"""饱和指数 SI（PHREEQC 可插拔扩展）的契约测试。

覆盖：
- pqi 生成器用私有黄金源数据（未公开研究数据）复现黄金 phreeqc_input.pqi：
  逐样品逐字段数值精确相等、元素行顺序一致；
- .sel 解析器读回黄金 selected_output_1.sel 的 100 个 SI 值，
  与审核过的 SI.csv 逐值精确相等；
- 扩展检测三态（absent / exe_missing / ready）；
- 异常标记阈值（方解石 |SI|>1.5、白云石 |SI|>2、石膏/岩盐 SI>0，含边界）；
- 扩展未就绪时 run_si 如实失败、不伪造结果；
- 结果页区块 AppTest 冒烟（无扩展 / 就绪两态）；
- HTML 报告带入 SI 章节（标注参考结果）与不带入两种情况；
- 后端 DELIVERY_MANIFEST 中 hydrochem_datalab 条目哈希零不符。
"""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]          # src/
UI = ROOT / "app" / "interface"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "phreeqc_si"
sys.path[:0] = [str(UI), str(ROOT / "app" / "hydrochem_datalab")]

import phreeqc_si_ext as pse  # noqa: E402
import report_generator as rg  # noqa: E402


def _load_run_si():
    path = ROOT / "extensions" / "phreeqc_si" / "run_si.py"
    spec = importlib.util.spec_from_file_location("run_si_bridge", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


run_si = _load_run_si()

SAMPLE_ORDER = ["D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10",
                "D11", "D12", "D13", "D15", "D16", "D18", "D20", "D21", "D22",
                "D23", "D24", "D26", "D27", "D28", "D29"]


def _samples_from_golden_xlsx() -> list[dict]:
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.load_workbook(FIXTURES / "source_2_2.xlsx", data_only=True)
    rows = list(wb["Sheet2"].iter_rows(values_only=True))
    hdr = rows[0]
    colmap = {"名称": "Sample", "Na+": "Na", "K+": "K", "Ca2+": "Ca",
              "Mg2+": "Mg", "Cl-": "Cl", "SO42-": "SO4", "HCO3-": "HCO3",
              "NO3-": "NO3", "F-": "F", "TDS": "TDS", "EC": "EC", "ph": "pH"}
    samples = []
    for r in rows[1:]:
        if r[0] is None:
            continue
        d = {colmap[h]: v for h, v in zip(hdr, r) if h in colmap}
        samples.append({
            "sample_id": str(d["Sample"]),
            "values": {c: (float(d[c]) if d.get(c) is not None else None)
                       for c in run_si.CSV_COLUMNS[1:]},
        })
    return samples


def _parse_pqi(text: str) -> dict[str, list[tuple[str, str]]]:
    """pqi → {样品: [(字段, 值), ...]}（保持行顺序）。"""
    blocks: dict[str, list[tuple[str, str]]] = {}
    cur = None
    for ln in text.splitlines():
        m = re.match(r"SOLUTION\s+\d+\s+(\S+)", ln)
        if m:
            cur = m.group(1)
            blocks[cur] = []
        elif cur and ln.startswith("    ") and ln.strip():
            parts = ln.split()
            blocks[cur].append((parts[0], parts[1]))
    return blocks


# ---------------------------------------------------------------- pqi 黄金复现

GOLDEN_FIXTURES_PRESENT = all(
    (FIXTURES / name).is_file()
    for name in ("source_2_2.xlsx", "phreeqc_input.pqi",
                 "selected_output_1.sel", "SI.csv"))
requires_golden_fixtures = pytest.mark.skipif(
    not GOLDEN_FIXTURES_PRESENT,
    reason="private golden fixtures are not distributed in the public repository")


@requires_golden_fixtures
def test_pqi_generator_reproduces_golden_values_and_order():
    samples = _samples_from_golden_xlsx()
    assert [s["sample_id"] for s in samples] == SAMPLE_ORDER
    generated = run_si.build_pqi(samples, 25.0)
    golden = (FIXTURES / "phreeqc_input.pqi").read_text(
        encoding="utf-8", errors="replace")
    g, n = _parse_pqi(golden), _parse_pqi(generated)
    assert set(g) == set(n) == set(SAMPLE_ORDER)
    for sid in SAMPLE_ORDER:
        assert [k for k, _ in n[sid]] == [k for k, _ in g[sid]], sid
        for (gk, gv), (nk, nv) in zip(g[sid], n[sid]):
            if gk == "units":
                assert nv == gv, (sid, gk)
            else:
                assert float(nv) == float(gv), (sid, gk, gv, nv)
    # 结构行：TITLE 温度行与 SELECTED_OUTPUT 与黄金一致
    assert "TITLE  temp = 25 C (assumed" in generated
    assert "-si" in generated and "Calcite   Dolomite   Gypsum   Halite" in generated
    assert generated.rstrip().endswith("END")


def test_pqi_omits_missing_ions_and_keeps_measured_zero():
    samples = [{"sample_id": "X1", "values": {
        "Na": 10.0, "K": 0.0, "Ca": None, "Mg": 5.0, "Cl": 8.0,
        "SO4": None, "HCO3": 61.0, "CO3": None, "NO3": None, "F": None,
        "TDS": None, "EC": None, "pH": 7.5}}]
    text = run_si.build_pqi(samples, 25.0)
    block = _parse_pqi(text)["X1"]
    keys = [k for k, _ in block]
    assert "K" in keys and dict(block)["K"] == "0"      # 实测 0 照抄
    assert "Ca" not in keys and "S(6)" not in keys      # 缺失整行省略
    assert "N(5)" not in keys and "F" not in keys


# ---------------------------------------------------------------- .sel 黄金解析

@requires_golden_fixtures
def test_sel_parser_reproduces_golden_si_values():
    parsed = run_si.parse_sel(
        (FIXTURES / "selected_output_1.sel").read_text(encoding="utf-8"))
    assert len(parsed) == 25
    expected = {}
    with (FIXTURES / "SI.csv").open(encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            expected[row["样品编号"]] = {
                m: float(row["SI_" + m]) for m in run_si.MINERALS}
    for idx, sid in enumerate(SAMPLE_ORDER, start=1):
        for m in run_si.MINERALS:
            assert parsed[idx][m] == expected[sid][m], (sid, m)


# ---------------------------------------------------------------- 检测三态

def _make_ext(app_home: Path, *, binaries: bool) -> Path:
    ext = app_home / "extensions" / "phreeqc_si"
    ext.mkdir(parents=True)
    (ext / "extension.json").write_text(
        json.dumps({"name": "phreeqc_si", "version": "1.0.0",
                    "display_name": "饱和指数 SI（PHREEQC）",
                    "entry": "run_si.py"}), encoding="utf-8")
    (ext / "run_si.py").write_text("# stub\n", encoding="utf-8")
    if binaries:
        (ext / "bin").mkdir()
        (ext / "bin" / "phreeqc.exe").write_bytes(b"MZ-stub")
        (ext / "database").mkdir()
        (ext / "database" / "phreeqc.dat").write_text("# stub\n",
                                                      encoding="utf-8")
    return ext


def test_detect_absent(tmp_path):
    state = pse.detect_extension(tmp_path)
    assert state["status"] == "absent"


def test_detect_exe_missing(tmp_path):
    _make_ext(tmp_path, binaries=False)
    state = pse.detect_extension(tmp_path)
    assert state["status"] == "exe_missing"
    assert state["meta"]["version"] == "1.0.0"


def test_detect_ready(tmp_path):
    _make_ext(tmp_path, binaries=True)
    state = pse.detect_extension(tmp_path)
    assert state["status"] == "ready"


def test_run_si_honest_failure_without_extension(tmp_path):
    profiles = [{"sample_id": "GW-01",
                 "mg": {"Na": 18.0, "Ca": 82.0, "Mg": 24.0, "Cl": 22.0,
                        "SO4": 45.0, "HCO3": 305.0, "pH": 7.4}}]
    result = pse.run_si(tmp_path, profiles, 25.0)
    assert result["ok"] is False
    assert result["rows"] == []
    assert result["failures"]  # 如实报告，不伪造数值


# ---------------------------------------------------------------- CSV 契约

def test_profiles_csv_full_precision_no_rounding():
    profiles = [{"sample_id": "D2",
                 "mg": {"HCO3": 354.47072727272727, "Na": 96.2178,
                        "pH": 7.99}}]
    rows = list(csv.reader(io.StringIO(
        pse.samples_csv_bytes(profiles).decode("utf-8-sig"))))
    assert rows[0] == pse.CSV_COLUMNS
    d = dict(zip(pse.CSV_COLUMNS, rows[1]))
    assert float(d["HCO3"]) == 354.47072727272727  # 全精度，不 round 到 4 位
    assert d["Ca"] == ""                            # 缺失留空


# ---------------------------------------------------------------- 异常标记

def test_si_flags_thresholds_and_boundaries():
    base = {"Calcite": 0.5, "Dolomite": 1.0, "Gypsum": -1.0, "Halite": -6.0}
    assert pse.si_flags(base) == []
    # 边界：恰等于阈值不标记
    assert pse.si_flags({**base, "Calcite": 1.5}) == []
    assert pse.si_flags({**base, "Calcite": -1.5}) == []
    assert pse.si_flags({**base, "Dolomite": 2.0}) == []
    assert pse.si_flags({**base, "Gypsum": 0.0}) == []
    # 越界：逐项标记
    assert pse.si_flags({**base, "Calcite": 1.51}) == ["方解石 |SI|>1.5"]
    assert pse.si_flags({**base, "Calcite": -1.6}) == ["方解石 |SI|>1.5"]
    assert pse.si_flags({**base, "Dolomite": 2.01}) == ["白云石 |SI|>2.0"]
    assert pse.si_flags({**base, "Gypsum": 0.01}) == ["石膏 SI>0"]
    assert pse.si_flags({**base, "Halite": 0.5}) == ["岩盐 SI>0"]


# ---------------------------------------------------------------- 报告带入

_PROFILE = {
    "sample_id": "S-01", "cbe_pct": 1.2, "sum_cation": 12.0,
    "sum_anion": 11.7, "status": "合格", "water_type": "HCO3-Na",
    "tds": 800.0, "tds_estimated": False, "pH": 7.8,
    "cation_pct": {"Ca": 20.0, "Mg": 15.0, "Na+K": 65.0},
    "anion_pct": {"HCO3+CO3": 55.0, "SO4": 20.0, "Cl": 25.0},
    "gibbs_cat_ratio": 0.7, "gibbs_ani_ratio": 0.4,
    "gb14848": {"summary": "符合 III 类参考", "exceeded": [], "ok": True},
}

_SI_RESULT = {
    "ok": True,
    "rows": [{"样品编号": "S-01", "Calcite": 0.4321, "Dolomite": 1.2345,
              "Gypsum": -1.9876, "Halite": -6.5432, "标记": ""}],
    "provenance": {"version": "3.8.6-17100", "database": "phreeqc.dat",
                   "temperature_c": 25.0},
    "failures": [], "warnings": [], "files": {}, "log": "",
}


def test_report_includes_si_section_when_computed():
    doc = rg.build_html_report(
        project_name="演示项目", batch_name="demo.xlsx", actor="tester",
        profiles=[_PROFILE], phreeqc_si=_SI_RESULT)
    assert "饱和指数（PHREEQC 扩展计算，参考结果）" in doc
    assert "0.4321" in doc and "S-01" in doc
    assert "3.8.6-17100" in doc


def test_report_omits_si_section_when_not_computed():
    doc = rg.build_html_report(
        project_name="演示项目", batch_name="demo.xlsx", actor="tester",
        profiles=[_PROFILE])
    assert "饱和指数（PHREEQC 扩展计算，参考结果）" not in doc


# ---------------------------------------------------------------- AppTest 冒烟

def _run_block_apptest(tmp_path, app_home: Path):
    from streamlit.testing.v1 import AppTest

    profiles = [{"sample_id": "GW-01",
                 "mg": {"Na": 18.0, "K": 2.1, "Ca": 82.0, "Mg": 24.0,
                        "Cl": 22.0, "SO4": 45.0, "HCO3": 305.0,
                        "NO3": 5.2, "TDS": 512.0, "EC": 780.0, "pH": 7.4}}]
    script = tmp_path / "si_block_app.py"
    script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(UI)!r})\n"
        "from pathlib import Path\n"
        "from phreeqc_si_ext import render_phreeqc_si_block\n"
        f"profiles = {profiles!r}\n"
        f"render_phreeqc_si_block(profiles, app_home=Path({str(app_home)!r}),"
        " state_key='smoke')\n",
        encoding="utf-8")
    at = AppTest.from_file(str(script), default_timeout=60)
    at.run()
    return at


def test_block_renders_without_extension(tmp_path):
    at = _run_block_apptest(tmp_path, tmp_path / "nohome")
    assert not at.exception
    assert len(at.download_button) >= 1  # 无扩展时仍提供 CSV 数据包
    assert any("未检测到 PHREEQC 扩展" in i.value for i in at.info)


def test_block_renders_ready_state(tmp_path):
    home = tmp_path / "home"
    _make_ext(home, binaries=True)
    at = _run_block_apptest(tmp_path, home)
    assert not at.exception
    assert any("已就绪" in s.value for s in at.success)
    assert len(at.number_input) == 1
    assert at.number_input[0].value == 25.0  # 无实测水温时默认假设 25 °C


# ---------------------------------------------------------------- 后端未动

def test_backend_manifest_hashes_unchanged():
    manifest = json.loads(
        (ROOT / "DELIVERY_MANIFEST.json").read_text(encoding="utf-8"))
    backend = {k: v for k, v in manifest["files"].items()
               if k.startswith("app/hydrochem_datalab/")}
    assert len(backend) == 180
    mismatches = []
    for rel, meta in backend.items():
        f = ROOT / rel
        if not f.is_file():
            mismatches.append((rel, "missing"))
            continue
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        if digest != meta["sha256"]:
            mismatches.append((rel, "hash"))
    assert mismatches == []
