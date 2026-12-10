"""core.cbe 测试：黄金样品、缺失离子、全零行、阈值边界、不修改输入。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from core.cbe import (
    CBE_COL_CBE_PCT,
    CBE_COL_IONS_EXCLUDED,
    CBE_COL_IONS_USED,
    CBE_COL_MISSING_IONS,
    CBE_COL_MISSING_TYPE,
    CBE_COL_STATUS,
    CBE_COL_STATUS_DETAIL,
    CBE_COL_SUM_ANION,
    CBE_COL_SUM_CATION,
    CBE_COL_TRACE,
    CBE_OUTPUT_COLUMNS,
    CBEInputError,
    cbe_notes,
    cbe_thresholds,
    classify_cbe,
    compute_cbe,
    explain_cbe,
)
from core.constants import (
    CONSTANTS_VERSION,
    DEFAULT_ANIONS,
    DEFAULT_CATIONS,
    IONS,
    STATUS_FAIL,
    STATUS_NOT_COMPUTABLE,
    STATUS_PASS,
    STATUS_WARNING,
    CBEThresholds,
    UnknownIonError,
)
from core.units import mg_to_meq

#: 任务书黄金样品 A（mg/L）
GOLDEN_A_MG = {
    "Na": 100.0,
    "K": 5.0,
    "Ca": 60.0,
    "Mg": 20.0,
    "HCO3": 300.0,
    "Cl": 90.0,
    "SO4": 80.0,
    "NO3": 10.0,
    "F": 1.0,
}


def golden_frame(overrides: dict | None = None) -> pd.DataFrame:
    """把黄金样品 A 从 mg/L 换算成 meq/L 表（走真实 units 路径，不手写 meq 数字）。"""
    values = dict(GOLDEN_A_MG)
    if overrides:
        values.update(overrides)
    return pd.DataFrame([{ion: mg_to_meq(mg, ion) for ion, mg in values.items()}])


def two_ion_frame(na_meq: float, cl_meq: float) -> pd.DataFrame:
    """只让 Na 与 Cl 非零，便于精确构造 CBE 边界。"""
    return pd.DataFrame(
        [{"Na": na_meq, "K": 0.0, "Ca": 0.0, "Mg": 0.0, "HCO3": 0.0, "Cl": cl_meq, "SO4": 0.0}]
    )


# =====================================================================
# 黄金测试
# =====================================================================
def test_golden_sample_a():
    out = compute_cbe(golden_frame())
    row = out.iloc[0]

    assert row[CBE_COL_SUM_CATION] == pytest.approx(9.117, abs=0.01)
    assert row[CBE_COL_SUM_ANION] == pytest.approx(9.335, abs=0.01)
    assert row[CBE_COL_CBE_PCT] == pytest.approx(-1.18, abs=0.02)
    assert round(float(row[CBE_COL_CBE_PCT]), 2) == pytest.approx(-1.18)
    assert row[CBE_COL_STATUS] == STATUS_PASS
    assert row[CBE_COL_STATUS_DETAIL] == ""
    assert row[CBE_COL_MISSING_IONS] == ""
    assert row[CBE_COL_MISSING_TYPE] == ""
    # 8 个离子全部计入；K 在表里 → 不应出现 K 缺列提示
    notes = cbe_notes(out)
    assert not any("K⁺ 列不存在" in note for note in notes)
    # CO₃²⁻ 缺列只做整表提示（一次），不在样品行重复
    assert sum("CO₃²⁻" in note for note in notes) == 1
    assert "cbe_note" not in out.columns


def test_golden_sample_b_high_na():
    out = compute_cbe(golden_frame({"Na": 300.0}))
    row = out.iloc[0]

    assert row[CBE_COL_SUM_CATION] == pytest.approx(17.817, abs=0.01)
    assert row[CBE_COL_CBE_PCT] == pytest.approx(31.239, abs=0.01)
    # 规格书写 CBE≈+31.2%（一位小数）；精算 31.239 四舍五入到一位正是 31.2
    assert round(float(row[CBE_COL_CBE_PCT]), 1) == pytest.approx(31.2)
    assert row[CBE_COL_STATUS] == STATUS_FAIL


def test_cbe_formula_matches_sums():
    out = compute_cbe(golden_frame())
    row = out.iloc[0]
    expected = (row[CBE_COL_SUM_CATION] - row[CBE_COL_SUM_ANION]) / (
        row[CBE_COL_SUM_CATION] + row[CBE_COL_SUM_ANION]
    ) * 100.0
    assert row[CBE_COL_CBE_PCT] == pytest.approx(expected, rel=1e-12)


def test_only_summary_columns_added_and_original_preserved():
    frame = golden_frame()
    original_columns = list(frame.columns)
    out = compute_cbe(frame)
    assert list(out.columns) == original_columns + list(CBE_OUTPUT_COLUMNS)
    assert out.shape == (1, len(original_columns) + len(CBE_OUTPUT_COLUMNS))
    for column in original_columns:
        assert out[column].iloc[0] == pytest.approx(frame[column].iloc[0])


def test_input_frame_is_not_modified():
    frame = golden_frame()
    snapshot = frame.copy(deep=True)
    compute_cbe(frame)
    pd.testing.assert_frame_equal(frame, snapshot)


# =====================================================================
# 缺失 / 不可计算
# =====================================================================
def test_missing_required_column_blocks_whole_table():
    frame = golden_frame().drop(columns=["SO4"])
    out = compute_cbe(frame)
    row = out.iloc[0]
    assert row[CBE_COL_STATUS] == STATUS_NOT_COMPUTABLE
    assert pd.isna(row[CBE_COL_CBE_PCT])
    assert pd.isna(row[CBE_COL_SUM_CATION])
    assert pd.isna(row[CBE_COL_SUM_ANION])
    assert "SO4" in row[CBE_COL_MISSING_IONS]
    assert "缺少必需离子列" in row[CBE_COL_STATUS_DETAIL]
    assert "不以 0 代替" in row[CBE_COL_STATUS_DETAIL]


def test_missing_required_value_blocks_only_that_row():
    frame = pd.concat([golden_frame(), golden_frame()], ignore_index=True)
    frame.loc[0, "Ca"] = np.nan
    out = compute_cbe(frame)

    assert out.loc[0, CBE_COL_STATUS] == STATUS_NOT_COMPUTABLE
    assert pd.isna(out.loc[0, CBE_COL_CBE_PCT])
    assert pd.isna(out.loc[0, CBE_COL_SUM_CATION])
    assert "Ca" in out.loc[0, CBE_COL_MISSING_IONS]
    assert "Ca" in out.loc[0, CBE_COL_STATUS_DETAIL]

    assert out.loc[1, CBE_COL_STATUS] == STATUS_PASS
    assert out.loc[1, CBE_COL_CBE_PCT] == pytest.approx(-1.18, abs=0.02)


def test_missing_k_column_allowed_but_noted():
    frame = golden_frame().drop(columns=["K"])
    out = compute_cbe(frame)
    row = out.iloc[0]

    assert row[CBE_COL_STATUS] == STATUS_PASS
    assert row[CBE_COL_SUM_CATION] == pytest.approx(9.117 - 0.1279, abs=0.01)
    assert row[CBE_COL_CBE_PCT] == pytest.approx(-1.88, abs=0.02)
    assert row[CBE_COL_MISSING_TYPE] == ""
    # 缺列是整表提示，不写进样品行
    assert any("K⁺ 列不存在" in note for note in cbe_notes(out))
    assert "K" not in row[CBE_COL_MISSING_IONS]


def test_missing_optional_anion_value_blocks_row_instead_of_zero_fill():
    frame = golden_frame()
    frame["NO3"] = np.nan
    out = compute_cbe(frame)
    assert out.loc[0, CBE_COL_STATUS] == STATUS_NOT_COMPUTABLE
    assert out.loc[0, CBE_COL_MISSING_TYPE] == "缺值"
    assert "NO3" in out.loc[0, CBE_COL_MISSING_IONS]


def test_all_zero_row_returns_nan_without_division_error():
    out = compute_cbe(two_ion_frame(0.0, 0.0))
    row = out.iloc[0]
    assert row[CBE_COL_SUM_CATION] == pytest.approx(0.0)
    assert row[CBE_COL_SUM_ANION] == pytest.approx(0.0)
    assert pd.isna(row[CBE_COL_CBE_PCT])
    assert row[CBE_COL_STATUS] == STATUS_NOT_COMPUTABLE
    assert "ΣC+ΣA=0" in row[CBE_COL_STATUS_DETAIL]


def test_zero_row_does_not_contaminate_other_rows():
    frame = pd.concat([golden_frame(), two_ion_frame(0.0, 0.0)], ignore_index=True)
    out = compute_cbe(frame)
    assert out.loc[0, CBE_COL_STATUS] == STATUS_PASS
    assert out.loc[1, CBE_COL_STATUS] == STATUS_NOT_COMPUTABLE


def test_empty_frame_gets_columns_without_error():
    frame = pd.DataFrame(columns=["Na", "Ca", "Mg", "HCO3", "Cl", "SO4"])
    out = compute_cbe(frame)
    assert len(out) == 0
    assert set(CBE_OUTPUT_COLUMNS) <= set(out.columns)


# =====================================================================
# 阈值边界
# =====================================================================
@pytest.mark.parametrize(
    "na, cl, expected",
    [
        (210.0, 190.0, STATUS_PASS),     # CBE = +5.000 → 恰为阈值，合格
        (190.0, 210.0, STATUS_PASS),     # CBE = −5.000
        (220.0, 180.0, STATUS_WARNING),  # CBE = +10.000 → 恰为阈值，警告
        (180.0, 220.0, STATUS_WARNING),  # CBE = −10.000
        (220.04, 180.0, STATUS_FAIL),    # CBE ≈ +10.009 → 超出警告上限
        (179.96, 220.0, STATUS_FAIL),    # CBE ≈ −10.009
    ],
)
def test_threshold_boundaries_on_computed_rows(na, cl, expected):
    out = compute_cbe(two_ion_frame(na, cl))
    assert out.loc[0, CBE_COL_CBE_PCT] == pytest.approx((na - cl) / (na + cl) * 100.0)
    assert out.loc[0, CBE_COL_STATUS] == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        (0.0, STATUS_PASS),
        (5.0, STATUS_PASS),
        (-5.0, STATUS_PASS),
        (5.0000001, STATUS_WARNING),
        (-5.0000001, STATUS_WARNING),
        (10.0, STATUS_WARNING),
        (-10.0, STATUS_WARNING),
        (10.0000001, STATUS_FAIL),
        (25.0, STATUS_FAIL),
        (float("nan"), STATUS_NOT_COMPUTABLE),
        (float("inf"), STATUS_NOT_COMPUTABLE),
    ],
)
def test_classify_cbe_values(value, expected):
    assert classify_cbe(value) == expected


def test_classify_cbe_array_and_custom_thresholds():
    result = classify_cbe([0.0, 3.0, 4.0, 8.0, np.nan], CBEThresholds(2.0, 6.0))
    assert isinstance(result, np.ndarray)
    assert list(result) == [
        STATUS_PASS,
        STATUS_WARNING,
        STATUS_WARNING,
        STATUS_FAIL,
        STATUS_NOT_COMPUTABLE,
    ]


def test_custom_thresholds_accepted_as_dataclass_and_mapping():
    frame = golden_frame()  # CBE ≈ −1.18
    out_strict = compute_cbe(frame, CBEThresholds(1.0, 3.0))
    assert out_strict.loc[0, CBE_COL_STATUS] == STATUS_WARNING

    out_mapping = compute_cbe(frame, {"pass_limit_pct": 1.0, "warn_limit_pct": 3.0})
    assert out_mapping.loc[0, CBE_COL_STATUS] == STATUS_WARNING

    out_loose = compute_cbe(frame, {"pass_limit_pct": 2.0, "warn_limit_pct": 6.0})
    assert out_loose.loc[0, CBE_COL_STATUS] == STATUS_PASS


def test_threshold_mapping_missing_key_raises():
    with pytest.raises(CBEInputError):
        compute_cbe(golden_frame(), {"pass_limit_pct": 5.0})


# =====================================================================
# 列识别与参数校验
# =====================================================================
def test_symbol_style_columns_are_recognized():
    frame = pd.DataFrame(
        {
            "Na+": [mg_to_meq(100.0, "Na")],
            "K+": [mg_to_meq(5.0, "K")],
            "Ca2+": [mg_to_meq(60.0, "Ca")],
            "Mg2+": [mg_to_meq(20.0, "Mg")],
            "HCO3-": [mg_to_meq(300.0, "HCO3")],
            "Cl-": [mg_to_meq(90.0, "Cl")],
            "SO4 2-": [mg_to_meq(80.0, "SO4")],
            "NO3-": [mg_to_meq(10.0, "NO3")],
            "F-": [mg_to_meq(1.0, "F")],
        }
    )
    out = compute_cbe(frame)
    assert out.loc[0, CBE_COL_SUM_CATION] == pytest.approx(9.117, abs=0.01)
    assert out.loc[0, CBE_COL_SUM_ANION] == pytest.approx(9.335, abs=0.01)
    assert out.loc[0, CBE_COL_STATUS] == STATUS_PASS


def test_duplicate_ion_columns_rejected():
    frame = golden_frame()
    frame["Na⁺"] = 1.0
    with pytest.raises(CBEInputError):
        compute_cbe(frame)


def test_existing_output_column_rejected():
    frame = golden_frame()
    frame["status"] = "历史列"
    with pytest.raises(CBEInputError):
        compute_cbe(frame)


def test_non_numeric_column_rejected():
    frame = golden_frame()
    frame["Na"] = ["不是数字"]
    with pytest.raises(CBEInputError):
        compute_cbe(frame)


def test_non_dataframe_rejected():
    with pytest.raises(CBEInputError):
        compute_cbe({"Na": 1.0})


def test_unknown_ion_argument_rejected():
    with pytest.raises(UnknownIonError):
        compute_cbe(golden_frame(), cations=("Fe",))


def test_required_ion_left_out_of_its_side_rejected():
    with pytest.raises(CBEInputError):
        compute_cbe(golden_frame(), cations=("Na", "K", "Mg"))  # 漏掉 Ca


def test_wrong_charge_side_rejected():
    with pytest.raises(CBEInputError):
        compute_cbe(golden_frame(), anions=DEFAULT_ANIONS + ("NH4",))


# =====================================================================
# 可选离子
# =====================================================================
def test_optional_ions_excluded_by_default_then_includable():
    frame = golden_frame()
    frame["NH4"] = 1.0
    frame["NO2"] = 0.5

    out_default = compute_cbe(frame)
    assert out_default.loc[0, CBE_COL_SUM_CATION] == pytest.approx(9.117, abs=0.01)
    assert out_default.loc[0, CBE_COL_SUM_ANION] == pytest.approx(9.335, abs=0.01)
    notes = cbe_notes(out_default)
    assert any("NH₄⁺" in note for note in notes)
    assert any("NO₂⁻" in note for note in notes)

    out_included = compute_cbe(
        frame,
        cations=DEFAULT_CATIONS + ("NH4",),
        anions=DEFAULT_ANIONS + ("NO2",),
    )
    assert out_included.loc[0, CBE_COL_SUM_CATION] == pytest.approx(9.117 + 1.0, abs=0.01)
    assert out_included.loc[0, CBE_COL_SUM_ANION] == pytest.approx(9.335 + 0.5, abs=0.01)


def test_negative_values_are_only_noted_never_changed():
    frame = golden_frame()
    frame["Ca"] = -frame["Ca"]
    out = compute_cbe(frame)
    assert out.loc[0, "Ca"] == pytest.approx(-golden_frame()["Ca"].iloc[0])
    assert any("负当量值" in note for note in cbe_notes(out))
    assert out.loc[0, CBE_COL_CBE_PCT] != pytest.approx(-1.18, abs=0.02)


# =====================================================================
# 缺列 / 缺值 的区别（2026-11-23 设计决定 2）
# =====================================================================
def test_missing_column_and_missing_value_are_distinguished():
    dropped = compute_cbe(golden_frame().drop(columns=["K"]))
    assert dropped.loc[0, CBE_COL_MISSING_TYPE] == ""
    assert dropped.loc[0, CBE_COL_STATUS] == STATUS_PASS
    assert any("K⁺ 列不存在" in note for note in cbe_notes(dropped))

    frame = pd.concat([golden_frame(), golden_frame()], ignore_index=True)
    frame.loc[0, "K"] = np.nan
    out = compute_cbe(frame)
    assert out.loc[0, CBE_COL_MISSING_TYPE] == "缺值"
    assert out.loc[0, CBE_COL_STATUS] == STATUS_NOT_COMPUTABLE
    assert out.loc[0, CBE_COL_STATUS_DETAIL].startswith("该行存在缺值")
    assert out.loc[1, CBE_COL_MISSING_TYPE] == ""
    assert out.loc[1, CBE_COL_STATUS] == STATUS_PASS
    # 列在，只是某个样品缺值 → 不能报"K 列不存在"
    assert not any("K⁺ 列不存在" in note for note in cbe_notes(out))


def test_required_missing_column_reports_type_and_wording():
    out = compute_cbe(golden_frame().drop(columns=["SO4"]))
    assert out.loc[0, CBE_COL_MISSING_TYPE] == "缺列"
    assert "缺列≠缺值" in out.loc[0, CBE_COL_STATUS_DETAIL]


def test_global_notes_are_collected_once_not_per_row():
    frame = pd.concat([golden_frame(), golden_frame()], ignore_index=True)
    out = compute_cbe(frame)
    notes = cbe_notes(out)
    assert isinstance(notes, tuple) and len(notes) >= 1
    assert len(notes) == len(set(notes))
    assert len(notes) <= 3  # 只有"CO₃²⁻ 缺列"这一类整表提示
    assert "cbe_note" not in out.columns


def test_threshold_snapshot_is_recorded_in_attrs():
    out = compute_cbe(golden_frame(), CBEThresholds(2.0, 6.0))
    assert cbe_thresholds(out) == {"pass_limit_pct": 2.0, "warn_limit_pct": 6.0}
    default_out = compute_cbe(golden_frame())
    assert cbe_thresholds(default_out) == {"pass_limit_pct": 5.0, "warn_limit_pct": 10.0}


# =====================================================================
# 离子参与追踪：ions_used / ions_excluded / cbe_trace
# =====================================================================
def _split(text: str) -> list:
    return [part for part in str(text).split(",") if part]


def test_ions_used_for_golden_sample_a():
    out = compute_cbe(golden_frame())
    assert out.loc[0, CBE_COL_IONS_USED] == "Na,K,Ca,Mg,HCO3,Cl,SO4,NO3,F"
    assert "CO3:COLUMN_ABSENT" in out.loc[0, CBE_COL_IONS_EXCLUDED]


def test_optional_ion_missing_column_recorded_but_calculation_allowed():
    out = compute_cbe(golden_frame())  # 无 CO3 列
    assert out.loc[0, CBE_COL_STATUS] == STATUS_PASS
    assert "CO3:COLUMN_ABSENT" in out.loc[0, CBE_COL_IONS_EXCLUDED]
    assert "CO3" not in _split(out.loc[0, CBE_COL_IONS_USED])


def test_required_ion_missing_column_records_reason_and_keeps_usable_ions():
    out = compute_cbe(golden_frame().drop(columns=["SO4"]))
    row = out.iloc[0]
    assert row[CBE_COL_STATUS] == STATUS_NOT_COMPUTABLE
    assert "SO4:COLUMN_ABSENT" in row[CBE_COL_IONS_EXCLUDED]
    assert "SO4" not in _split(row[CBE_COL_IONS_USED])
    assert "Na" in _split(row[CBE_COL_IONS_USED])
    assert row[CBE_COL_MISSING_TYPE] == "缺列"


def test_single_sample_missing_value_is_isolated_per_row():
    frame = pd.concat([golden_frame(), golden_frame()], ignore_index=True)
    frame.loc[0, "Ca"] = np.nan
    out = compute_cbe(frame)
    assert out.loc[0, CBE_COL_STATUS] == STATUS_NOT_COMPUTABLE
    assert "Ca:VALUE_MISSING" in out.loc[0, CBE_COL_IONS_EXCLUDED]
    assert "Ca" not in _split(out.loc[0, CBE_COL_IONS_USED])
    assert out.loc[1, CBE_COL_STATUS] == STATUS_PASS
    assert "Ca" in _split(out.loc[1, CBE_COL_IONS_USED])
    assert out.loc[1, CBE_COL_IONS_EXCLUDED] == "CO3:COLUMN_ABSENT"


def test_nh4_no2_default_exclusion_has_reason():
    frame = golden_frame()
    frame["NH4"] = 1.0
    frame["NO2"] = 0.5
    out = compute_cbe(frame)
    excluded = out.loc[0, CBE_COL_IONS_EXCLUDED]
    assert "NH4:OPTIONAL_DEFAULT_EXCLUDED" in excluded
    assert "NO2:OPTIONAL_DEFAULT_EXCLUDED" in excluded
    assert "NH4" not in _split(out.loc[0, CBE_COL_IONS_USED])


def test_ion_participation_is_independent_between_rows():
    frame = pd.concat([golden_frame(), golden_frame()], ignore_index=True)
    frame.loc[0, "K"] = np.nan
    frame.loc[1, "NO3"] = np.nan
    out = compute_cbe(frame)
    assert "K:VALUE_MISSING" in out.loc[0, CBE_COL_IONS_EXCLUDED]
    assert "NO3:VALUE_MISSING" not in out.loc[0, CBE_COL_IONS_EXCLUDED]
    assert "NO3:VALUE_MISSING" in out.loc[1, CBE_COL_IONS_EXCLUDED]
    assert "K:VALUE_MISSING" not in out.loc[1, CBE_COL_IONS_EXCLUDED]
    assert "K" not in _split(out.loc[0, CBE_COL_IONS_USED])
    assert "K" in _split(out.loc[1, CBE_COL_IONS_USED])


def test_trace_column_carries_thresholds_and_version():
    out = compute_cbe(golden_frame())
    trace = out.loc[0, CBE_COL_TRACE]
    assert isinstance(trace, dict)
    assert trace["constants_version"] == CONSTANTS_VERSION
    assert trace["thresholds"] == {"pass_limit_pct": 5.0, "warn_limit_pct": 10.0}
    assert trace["ions"]["Na"]["meq_per_l"] == pytest.approx(4.3497173, abs=1e-6)


# =====================================================================
# 非有限值（±inf）必须判"不可计算"，且不得替换成 0
# =====================================================================
@pytest.mark.parametrize("infinite, sign", [(np.inf, "+inf"), (-np.inf, "-inf")])
def test_infinite_ion_value_blocks_row(infinite, sign):
    frame = golden_frame()
    frame["Na"] = infinite
    snapshot = frame.copy(deep=True)
    out = compute_cbe(frame)
    row = out.iloc[0]
    assert row[CBE_COL_STATUS] == STATUS_NOT_COMPUTABLE
    assert np.isnan(row[CBE_COL_CBE_PCT])
    assert np.isnan(row[CBE_COL_SUM_CATION])
    assert "Na" in row[CBE_COL_STATUS_DETAIL]
    assert "非有限" in row[CBE_COL_STATUS_DETAIL]
    assert sign in row[CBE_COL_STATUS_DETAIL]
    assert "Na:NON_FINITE" in row[CBE_COL_IONS_EXCLUDED]
    assert row[CBE_COL_MISSING_TYPE] == "非有限值"
    # 原始表没有被替换成 0 或其它值
    pd.testing.assert_frame_equal(frame, snapshot)
    assert np.isinf(frame.loc[0, "Na"])


def test_infinite_value_does_not_affect_neighbour_row():
    frame = pd.concat([golden_frame(), golden_frame()], ignore_index=True)
    frame.loc[0, "F"] = np.inf
    out = compute_cbe(frame)
    assert out.loc[0, CBE_COL_STATUS] == STATUS_NOT_COMPUTABLE
    assert out.loc[1, CBE_COL_STATUS] == STATUS_PASS
    assert out.loc[1, CBE_COL_CBE_PCT] == pytest.approx(-1.1786, abs=1e-4)


# =====================================================================
# explain_cbe：逐项解释（样品 A）
# =====================================================================
def _sample_a_with_source():
    raw = pd.DataFrame([dict(GOLDEN_A_MG)])
    meq = golden_frame()
    units = {ion: "mg/L" for ion in GOLDEN_A_MG}
    return compute_cbe(meq, source=raw, source_units=units), raw, units


def test_explain_cbe_golden_sample_a_per_ion():
    out, raw, _units = _sample_a_with_source()
    explanation = explain_cbe(out.iloc[0])

    assert explanation["sample"] == 0
    assert explanation["constants_version"] == CONSTANTS_VERSION
    assert explanation["thresholds"] == {"pass_limit_pct": 5.0, "warn_limit_pct": 10.0}
    assert explanation["status"] == STATUS_PASS
    assert explanation["sum_cation"] == pytest.approx(9.117514, abs=1e-6)
    assert explanation["sum_anion"] == pytest.approx(9.334992, abs=1e-6)
    assert explanation["cbe_pct"] == pytest.approx(-1.1786, abs=1e-4)
    assert explanation["trace_available"] is True
    assert explanation["missing_metadata"] == []

    expected_order = ["Na", "K", "Ca", "Mg", "HCO3", "Cl", "SO4", "NO3", "F"]
    assert [item["ion"] for item in explanation["ions"]] == expected_order

    for item in explanation["ions"]:
        ion = item["ion"]
        ion_obj = IONS[ion]
        assert item["raw_value"] == pytest.approx(GOLDEN_A_MG[ion])
        assert item["raw_unit"] == "mg/L"
        assert item["meq_per_l"] == pytest.approx(mg_to_meq(GOLDEN_A_MG[ion], ion), abs=1e-9)
        assert item["factor_z_over_m"] == pytest.approx(
            ion_obj.charge / ion_obj.molar_mass
        )
        assert item["factor_to_meq"] == pytest.approx(ion_obj.charge / ion_obj.molar_mass)
        assert item["category"] == ion_obj.category
        assert item["meq_known"] is True

    excluded = {item["ion"]: item["reason"] for item in explanation["excluded"]}
    assert excluded["CO3"] == "COLUMN_ABSENT"


def test_explain_cbe_formula_uses_only_participating_ions():
    out, _raw, _units = _sample_a_with_source()
    formula = explain_cbe(out.iloc[0])["formula"]
    assert formula["cation"].startswith("ΣC = c(Na) + c(K) + c(Ca) + c(Mg) =")
    assert formula["cation"].endswith("= 9.117514 meq/L")
    assert formula["anion"].endswith("= 9.334992 meq/L")
    assert formula["cbe"].endswith("= -1.1786")
    assert "c(CO3)" not in formula["cation"] + formula["anion"]
    # 每个实际参与离子的符号都出现在求和式里
    for ion in ["Na", "K", "Ca", "Mg"]:
        assert f"c({ion})" in formula["cation"]


def test_explain_cbe_without_source_reports_missing_metadata_only():
    out = compute_cbe(golden_frame())
    explanation = explain_cbe(out.iloc[0])
    assert explanation["trace_available"] is True
    assert explanation["missing_metadata"] == ["Na", "K", "Ca", "Mg", "HCO3", "Cl", "SO4", "NO3", "F"]
    for item in explanation["ions"]:
        assert item["raw_value"] is None
        assert item["raw_unit"] is None
        assert item["factor_to_meq"] is None
        assert item["meq_known"] is True  # meq 来自真实计算结果，不是反推
    # 缺原始值不影响求和式的数值（meq 仍已知）
    assert explanation["formula"]["cbe"].endswith("= -1.1786")


def test_explain_cbe_without_trace_reports_honestly():
    out = compute_cbe(golden_frame()).drop(columns=[CBE_COL_TRACE])
    explanation = explain_cbe(out.iloc[0])
    assert explanation["trace_available"] is False
    assert len(explanation["missing_metadata"]) == 9
    assert "不可计算" in explanation["formula"]["cbe"]
    # 仍能读出参与离子（来自 ions_used 列），但不编造 meq
    assert [item["ion"] for item in explanation["ions"]][0] == "Na"
    assert all(item["meq_known"] is False for item in explanation["ions"])


def test_explain_cbe_not_computable_reports_reason():
    frame = golden_frame()
    frame["Ca"] = np.nan
    out = compute_cbe(frame)
    explanation = explain_cbe(out.iloc[0])
    assert explanation["status"] == STATUS_NOT_COMPUTABLE
    assert np.isnan(explanation["sum_cation"])
    assert "不可计算" in explanation["formula"]["cation"]
    assert "Ca" in [item["ion"] for item in explanation["excluded"]]


def test_explain_cbe_rejects_non_series():
    with pytest.raises(TypeError):
        explain_cbe({"status": STATUS_PASS})


# =====================================================================
# 阈值参数别名（pass_limit / warn_limit）
# =====================================================================
def test_threshold_alias_kwargs_on_compute_cbe():
    frame = golden_frame()  # CBE ≈ -1.18
    assert (
        compute_cbe(frame, pass_limit=1.0, warn_limit=3.0).loc[0, CBE_COL_STATUS]
        == STATUS_WARNING
    )
    assert (
        compute_cbe(frame, pass_limit=2.0, warn_limit=6.0).loc[0, CBE_COL_STATUS]
        == STATUS_PASS
    )
    # 与 thresholds 同值时允许
    assert (
        compute_cbe(frame, CBEThresholds(2.0, 6.0), pass_limit=2.0, warn_limit=6.0).loc[
            0, CBE_COL_STATUS
        ]
        == STATUS_PASS
    )


def test_threshold_alias_conflict_raises():
    with pytest.raises(CBEInputError):
        compute_cbe(golden_frame(), CBEThresholds(5.0, 10.0), pass_limit=2.0)
    with pytest.raises(CBEInputError):
        compute_cbe(golden_frame(), {"pass_limit": 5.0, "warn_limit": 10.0}, pass_limit=2.0)
    with pytest.raises(CBEInputError):
        compute_cbe(golden_frame(), {"pass_limit": 5.0})


def test_threshold_mapping_accepts_alias_keys():
    out = compute_cbe(golden_frame(), {"pass_limit": 1.0, "warn_limit": 3.0})
    assert out.loc[0, CBE_COL_STATUS] == STATUS_WARNING
    out_ok = compute_cbe(golden_frame(), {"pass_limit_pct": 2.0, "warn_limit_pct": 6.0})
    assert out_ok.loc[0, CBE_COL_STATUS] == STATUS_PASS


def test_classify_cbe_accepts_alias_kwargs():
    assert classify_cbe(4.0, pass_limit=2.0, warn_limit=6.0) == STATUS_WARNING
    assert classify_cbe(4.0, CBEThresholds(5.0, 10.0), pass_limit=5.0) == STATUS_PASS


def test_boundary_rules_unchanged_with_alias_names():
    assert classify_cbe(5.0, pass_limit=5.0, warn_limit=10.0) == STATUS_PASS
    assert classify_cbe(10.0, pass_limit=5.0, warn_limit=10.0) == STATUS_WARNING
    assert classify_cbe(10.0000001, pass_limit=5.0, warn_limit=10.0) == STATUS_FAIL