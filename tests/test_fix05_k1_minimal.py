"""修复批 05 最小修复（任务05 / R01+R02+近阈值）验收测试。

实验室基准 N=14.0067 实验室约定、显式 ELEMENT_MOLAR_MASS（C/S 保持现值
显式化）、CONSTANTS_VERSION 递增、run_si/deepseek 同步、R02 冲突无理由
拒绝+有理由留痕、近阈值 0.01pp 临界标记不改判级。全部合成数据，
期望值独立手算，不从生产常数反推。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app" / "interface"),
                str(ROOT / "app" / "hydrochem_datalab")]

from core.cbe import compute_cbe, explain_cbe  # noqa: E402
from core.constants import CONSTANTS_VERSION, ELEMENT_MOLAR_MASS  # noqa: E402
from core.reporting_basis import (  # noqa: E402
    normalize_observation, resolve_declaration_basis,
)

# 标准组（06 文件）：Cl=90；临界组 Cl=86.580862591 使参考 CBE=-5.00005%
BASE_MG = {"Na": 100, "K": 5, "Ca": 60, "Mg": 20, "HCO3": 300,
           "Cl": 90, "SO4": 80, "F": 1}
EQ = {"Na": 22.990, "K": 39.098, "Ca": 40.078 / 2, "Mg": 24.305 / 2,
      "HCO3": 61.017, "Cl": 35.45, "SO4": 96.06 / 2, "F": 18.998}


def _row(cl_mg, no3_value, basis):
    audit = normalize_observation("NO3", no3_value, "mg/L", basis)
    meq = {ion: v / EQ[ion] for ion, v in BASE_MG.items()}
    meq["Cl"] = cl_mg / EQ["Cl"]
    meq["NO3"] = audit["normalized_meq_per_l"]
    out = compute_cbe(pd.DataFrame([meq]))
    return audit, out.iloc[0]


def test_element_molar_mass_explicit_lab_convention():
    # N=14.0067 实验室约定；C/S 保持反推历史值显式化，本批不改 IUPAC
    assert ELEMENT_MOLAR_MASS["N"] == 14.0067
    assert ELEMENT_MOLAR_MASS["O"] == 15.999
    assert ELEMENT_MOLAR_MASS["H"] == 1.008
    assert ELEMENT_MOLAR_MASS["C"] == 12.012
    assert ELEMENT_MOLAR_MASS["S"] == 32.064
    assert ELEMENT_MOLAR_MASS["Ca"] == 40.078
    # 数值修正补丁版递增，旧结果可按版本区分约定
    assert CONSTANTS_VERSION == "1.0.1"


def test_equal_molar_exact_equivalence():
    audit_n, row_n = _row(90, 14.0067, "element_N")
    audit_i, row_i = _row(90, 62.004, "ion")
    assert abs(audit_n["normalized_meq_per_l"]
               - audit_i["normalized_meq_per_l"]) < 1e-12
    assert audit_n["normalized_meq_per_l"] == pytest.approx(1.0, abs=1e-12)
    assert abs(row_n["cbe_pct"] - row_i["cbe_pct"]) < 1e-9
    assert row_n["status"] == row_i["status"] == "警告"
    assert "14.0067" in audit_n["conversion_rationale"]
    # NO2/NH4 以 N 计同约定：14.0067 mg/L as N 恰好 1 meq/L
    for ion in ("NO2", "NH4"):
        a = normalize_observation(ion, 14.0067, "mg/L", "element_N")
        assert a["normalized_meq_per_l"] == pytest.approx(1.0, abs=1e-12)


def test_boundary_pair_both_warning_and_near_threshold_marked():
    _, row_n = _row(86.580862591, 14.0067, "element_N")
    _, row_i = _row(86.580862591, 62.004, "ion")
    assert row_n["cbe_pct"] == pytest.approx(-5.00005, abs=1e-6)
    assert row_i["cbe_pct"] == pytest.approx(-5.00005, abs=1e-6)
    # 临界两例同判警告（修复前以 N 计误判合格）
    assert row_n["status"] == row_i["status"] == "警告"
    for row in (row_n, row_i):
        assert row["cbe_trace"]["near_threshold"] is True
        assert "临界" in row["status_detail"]
        info = explain_cbe(row)
        assert info["near_threshold"] is True
        assert info["constants_version"] == "1.0.1"


def test_near_threshold_band_does_not_change_grading():
    # 距阈值 >0.01pp 不标记；恰在阈值上仍合格（等号归低档）但标记临界
    _, far = _row(90, 62.004, "ion")  # CBE≈-5.475，距 5% 阈值 0.475pp
    assert far["cbe_trace"]["near_threshold"] is False
    assert "临界" not in far["status_detail"]
    meq = {"Na": 10.5, "Ca": 1.0, "Mg": 1.0, "HCO3": 10.0, "Cl": 2.0,
           "SO4": 2.0}  # ΣC=12.5 ΣA=14? 下行改用整数构造精确 ±5
    meq = {"Na": 9.5, "Ca": 0.0, "Mg": 0.0, "HCO3": 10.5, "Cl": 0.0,
           "SO4": 0.0}  # (9.5-10.5)/20*100 = -5.0 恰好
    out = compute_cbe(pd.DataFrame([meq]))
    row = out.iloc[0]
    assert row["cbe_pct"] == pytest.approx(-5.0, abs=1e-12)
    assert row["status"] == "合格"
    assert row["cbe_trace"]["near_threshold"] is True


def _decl(header, selection=None):
    return {"metric_selection": "NO3", "original_header": header,
            "reporting_basis_selection": selection, "axis_reviews": {}}


def test_basis_conflict_without_reason_rejected():
    # 表头 NO3-N（阻断级 element_N 证据）+ 正式声明 ion、无理由 → 拒绝
    resolved = resolve_declaration_basis(
        _decl("NO3-N mg/L", "ion"), [], effective_basis="ion")
    assert resolved["blocking"] is True
    assert resolved["verification_state"] == "basis_conflict_unresolved"
    assert resolved["basis_conflict"]["declared"] == "ion"
    assert "NO3-N" in resolved["basis_conflict"]["header_evidence"]
    assert not resolved["basis_conflict"]["reason"]


def test_basis_conflict_with_reason_recorded():
    resolved = resolve_declaration_basis(
        _decl("NO3-N mg/L", "ion"), [], effective_basis="ion",
        override_reason="实验室原始记录确认该列为 NO3- 离子浓度，表头为旧模板误标")
    assert resolved["blocking"] is False
    assert resolved["basis"] == "ion"
    assert resolved["verification_state"] == "formal_review"
    conflict = resolved["basis_conflict"]
    assert conflict["declared"] == "ion"
    assert "旧模板误标" in conflict["reason"]
    # 声明字典携带理由同样生效（服务层入口，不依赖界面）
    decl = {**_decl("NO3-N mg/L", "ion"),
            "reporting_basis_override_reason": "原始记录核对为离子计"}
    resolved2 = resolve_declaration_basis(decl, [], effective_basis="ion")
    assert resolved2["blocking"] is False
    assert resolved2["basis_conflict"]["reason"] == "原始记录核对为离子计"
    # 空白理由不算理由
    resolved3 = resolve_declaration_basis(
        _decl("NO3-N mg/L", "ion"), [], effective_basis="ion",
        override_reason="   ")
    assert resolved3["blocking"] is True


def test_no_conflict_when_declaration_matches_header_or_plain():
    match = resolve_declaration_basis(
        _decl("NO3-N mg/L", "element_N"), [], effective_basis="element_N")
    assert match["blocking"] is False
    assert match["basis_conflict"] is None
    plain = resolve_declaration_basis(
        _decl("硝酸盐 mg/L", "ion"), [], effective_basis="ion")
    assert plain["blocking"] is False
    assert plain["basis_conflict"] is None
    # 总碱度表头声明 CaCO3 是消歧不是冲突；声明 ion 才是冲突
    alk = {"metric_selection": "HCO3", "original_header": "总碱度 mg/L",
           "reporting_basis_selection": "CaCO3", "axis_reviews": {}}
    assert resolve_declaration_basis(
        alk, [], effective_basis="CaCO3")["blocking"] is False
    alk_ion = {**alk, "reporting_basis_selection": "ion"}
    assert resolve_declaration_basis(
        alk_ion, [], effective_basis="ion")["blocking"] is True


def test_run_si_and_deepseek_synced_to_lab_convention():
    path = ROOT / "extensions" / "phreeqc_si" / "run_si.py"
    spec = importlib.util.spec_from_file_location("run_si_fix05", path)
    run_si = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run_si)
    values = {**BASE_MG, "NO3": 62.004, "pH": 7.5, "CO3": None,
              "TDS": None, "EC": None, "TEMP": None}
    text = run_si.build_pqi([{"sample_id": "K1", "values": values}], 25.0)
    # 修复批 14 起显式 as 声明：离子计原值 as NO3（不再换算裸写
    # 14.0067）；14.0067 实验室约定仍由下方 deepseek 同步断言守卫。
    assert "N(5)       62.0067 as NO3" in text  # 批 B：数据库 gfw 缩放
    import deepseek_service as ds
    assert "/14.0067" in ds._dual_verify_question()
    assert "14.007" not in ds._dual_verify_question()
    meq = ds._expected_ion_meq({"ion": "NO3", "raw_value": 14.0067,
                                "raw_unit": "mg/L",
                                "reporting_basis": "element_N"})
    assert meq == pytest.approx(1.0, abs=1e-12)
