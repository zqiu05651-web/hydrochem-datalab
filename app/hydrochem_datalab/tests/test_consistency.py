"""core/consistency.py 测试：meq/L 一致性验证与受控 CBE 入口。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from core.cbe import CBE_COL_STATUS, CBE_COL_TRACE, cbe_notes
from core.constants import STATUS_NOT_COMPUTABLE, STATUS_PASS
from core.consistency import (
    MEQ_ATOL,
    ConsistencyError,
    MeqConsistencyError,
    VerificationInputError,
    compute_cbe_verified as _raw_compute_cbe_verified,
    verify_meq_consistency as _raw_verify_meq_consistency,
)
from core.units import convert_dataframe
from detection_report import DetectionReport
from trace import TraceTable

#: 2b 起正式入口要求显式上下文 + 追溯覆盖；数学/边界测试用合成全覆盖 trace，
#: 门禁本身的行为由 tests/test_gate_context.py、test_trace_coverage.py 覆盖。
def _covering(meq):
    if not isinstance(meq, pd.DataFrame):
        return TraceTable(records=())
    from _trace_fixtures import covering_trace_table

    return covering_trace_table(meq)


def verify_meq_consistency(source_df, units_map, df_meq, **kwargs):
    kwargs.setdefault("trace_table", _covering(df_meq))
    kwargs.setdefault("detection_report", DetectionReport())
    return _raw_verify_meq_consistency(source_df, units_map, df_meq, **kwargs)


def compute_cbe_verified(source_df, units_map, df_meq, thresholds=None, **kwargs):
    kwargs.setdefault("trace_table", _covering(df_meq))
    kwargs.setdefault("detection_report", DetectionReport())
    return _raw_compute_cbe_verified(source_df, units_map, df_meq, thresholds, **kwargs)

GOLDEN = {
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


def make_pair(index=("D01",)) -> tuple[pd.DataFrame, dict, pd.DataFrame]:
    source = pd.DataFrame([dict(GOLDEN) for _ in index], index=list(index))
    units = {ion: "mg/L" for ion in GOLDEN}
    meq = convert_dataframe(source, units, "meq/L")
    return source, units, meq


# =====================================================================
# 全部一致
# =====================================================================
def test_all_consistent_returns_report():
    source, units, meq = make_pair(("D01", "D02"))
    report = verify_meq_consistency(source, units, meq)

    assert report.n_samples == 2
    assert report.n_cells == 18
    assert report.nan_pairs == 0
    assert set(report.compared_ions) == set(GOLDEN)
    assert report.warnings == ()
    assert report.to_dict()["atol"] == MEQ_ATOL


def test_inputs_are_not_modified():
    source, units, meq = make_pair()
    source_before = source.copy(deep=True)
    meq_before = meq.copy(deep=True)
    verify_meq_consistency(source, units, meq)
    pd.testing.assert_frame_equal(source, source_before)
    pd.testing.assert_frame_equal(meq, meq_before)


# =====================================================================
# 不一致
# =====================================================================
def test_single_ion_mismatch_reports_details():
    source, units, meq = make_pair()
    meq.loc["D01", "Ca"] += 1e-6

    with pytest.raises(MeqConsistencyError) as excinfo:
        verify_meq_consistency(source, units, meq)

    error = excinfo.value
    assert len(error.issues) == 1
    issue = error.issues[0]
    assert issue.kind == "value_mismatch"
    assert issue.sample == "D01"
    assert issue.ion == "Ca"
    assert issue.diff == pytest.approx(1e-6, rel=1e-6)
    assert "D01" in str(error) and "Ca" in str(error)


def test_multiple_mismatches_are_all_reported():
    source, units, meq = make_pair()
    meq.loc["D01", "Ca"] += 1e-6
    meq.loc["D01", "Na"] += 1e-5
    with pytest.raises(MeqConsistencyError) as excinfo:
        verify_meq_consistency(source, units, meq)
    kinds = {(issue.sample, issue.ion) for issue in excinfo.value.issues}
    assert ("D01", "Ca") in kinds and ("D01", "Na") in kinds
    assert len(excinfo.value.issues) == 2


def test_tolerance_is_one_nano_equivalent():
    source, units, meq = make_pair()
    # 0.5e-9 在容差内
    meq.loc["D01", "Ca"] += 0.5e-9
    report = verify_meq_consistency(source, units, meq)
    assert report.n_cells == 9

    meq2 = make_pair()[2]
    meq2.loc["D01", "Ca"] += 5e-9
    with pytest.raises(MeqConsistencyError):
        verify_meq_consistency(source, units, meq2)


# =====================================================================
# 样品编号 / 离子列
# =====================================================================
def test_sample_id_mismatch_is_rejected():
    source, units, meq = make_pair(("D01", "D02"))
    meq = meq.rename(index={"D02": "D99"})
    with pytest.raises(MeqConsistencyError) as excinfo:
        verify_meq_consistency(source, units, meq)
    assert any(issue.kind == "sample_mismatch" for issue in excinfo.value.issues)


def test_sample_order_mismatch_is_rejected():
    source, units, meq = make_pair(("D01", "D02"))
    meq = meq.iloc[::-1]
    with pytest.raises(MeqConsistencyError):
        verify_meq_consistency(source, units, meq)


def test_duplicate_sample_id_is_rejected():
    source, units, meq = make_pair()
    source = pd.concat([source, source], ignore_index=False)
    meq = pd.concat([meq, meq], ignore_index=False)
    with pytest.raises(MeqConsistencyError) as excinfo:
        verify_meq_consistency(source, units, meq)
    assert any(issue.kind == "duplicate_sample" for issue in excinfo.value.issues)


def test_missing_ion_column_in_source_is_rejected():
    source, units, meq = make_pair()
    source = source.drop(columns=["SO4"])
    with pytest.raises(MeqConsistencyError) as excinfo:
        verify_meq_consistency(source, units, meq)
    kinds = {issue.kind for issue in excinfo.value.issues}
    assert "missing_ion" in kinds


def test_extra_source_ion_only_warns():
    source, units, meq = make_pair()
    source["NH4"] = 1.0
    units["NH4"] = "mg/L"
    report = verify_meq_consistency(source, units, meq)
    assert report.warnings
    assert any("NH4" in warning or "NH₄" in warning for warning in report.warnings)


# =====================================================================
# 缺失值 / 非有限值 / 单位
# =====================================================================
def test_nan_on_both_sides_is_counted_not_failed():
    source, units, meq = make_pair()
    source.loc["D01", "K"] = np.nan
    meq.loc["D01", "K"] = np.nan
    report = verify_meq_consistency(source, units, meq)
    assert report.nan_pairs == 1
    assert report.n_cells == 8


def test_nan_on_one_side_fails():
    source, units, meq = make_pair()
    meq.loc["D01", "Na"] = np.nan
    with pytest.raises(MeqConsistencyError) as excinfo:
        verify_meq_consistency(source, units, meq)
    assert excinfo.value.issues[0].kind == "nan_mismatch"


def test_infinite_source_fails():
    source, units, meq = make_pair()
    source.loc["D01", "Na"] = np.inf
    with pytest.raises(MeqConsistencyError) as excinfo:
        verify_meq_consistency(source, units, meq)
    assert any(issue.kind == "non_finite" for issue in excinfo.value.issues)


def test_infinite_meq_fails():
    source, units, meq = make_pair()
    meq.loc["D01", "Na"] = -np.inf
    with pytest.raises(MeqConsistencyError) as excinfo:
        verify_meq_consistency(source, units, meq)
    assert any(issue.kind == "non_finite" for issue in excinfo.value.issues)


def test_missing_unit_fails():
    source, units, meq = make_pair()
    del units["Na"]
    with pytest.raises(MeqConsistencyError) as excinfo:
        verify_meq_consistency(source, units, meq)
    assert any(issue.kind == "missing_unit" for issue in excinfo.value.issues)


def test_unknown_unit_fails():
    source, units, meq = make_pair()
    units["Na"] = "ppm"
    with pytest.raises(MeqConsistencyError) as excinfo:
        verify_meq_consistency(source, units, meq)
    assert any(issue.kind == "unknown_unit" for issue in excinfo.value.issues)


def test_non_dataframe_inputs_rejected():
    source, units, meq = make_pair()
    with pytest.raises(VerificationInputError):
        verify_meq_consistency(dict(GOLDEN), units, meq)
    with pytest.raises(VerificationInputError):
        verify_meq_consistency(source, units, {"Na": 1})


# =====================================================================
# 受控 CBE 入口
# =====================================================================
def test_compute_cbe_verified_returns_cbe_and_report():
    source, units, meq = make_pair()
    result = compute_cbe_verified(source, units, meq)

    assert result.verification.n_samples == 1
    assert result.cbe.loc["D01", "status"] == STATUS_PASS
    assert float(result.cbe.loc["D01", "cbe_pct"]) == pytest.approx(-1.1786, abs=1e-4)
    assert float(result.cbe.loc["D01", "sum_cation"]) == pytest.approx(9.117514, abs=1e-6)
    # CBE trace 里带上了原始浓度与单位
    trace = result.cbe.loc["D01", CBE_COL_TRACE]
    assert trace["ions"]["Na"]["raw_value"] == pytest.approx(100.0)
    assert trace["ions"]["Na"]["raw_unit"] == "mg/L"


def test_compute_cbe_verified_explain_works():
    source, units, meq = make_pair()
    result = compute_cbe_verified(source, units, meq)
    explanation = result.explain("D01")
    assert explanation["sample"] == "D01"
    assert explanation["status"] == STATUS_PASS
    assert explanation["ions"][0]["raw_value"] == pytest.approx(100.0)
    assert explanation["formula"]["cbe"].endswith("= -1.1786")


def test_compute_cbe_verified_refuses_redundant_source_kwargs():
    source, units, meq = make_pair()
    with pytest.raises(VerificationInputError):
        compute_cbe_verified(source, units, meq, source=source)


def test_compute_cbe_verified_does_not_call_cbe_when_verification_fails():
    source, units, meq = make_pair()
    meq.loc["D01", "Na"] += 1e-6
    with pytest.raises(MeqConsistencyError):
        compute_cbe_verified(source, units, meq)


def test_cbe_still_reports_missing_value_as_not_computable():
    source, units, meq = make_pair()
    source.loc["D01", "Ca"] = np.nan
    meq.loc["D01", "Ca"] = np.nan
    result = compute_cbe_verified(source, units, meq)
    assert result.verification.nan_pairs == 1
    assert result.cbe.loc["D01", CBE_COL_STATUS] == STATUS_NOT_COMPUTABLE


def test_verification_error_mentions_ion_and_value():
    source, units, meq = make_pair()
    meq.loc["D01", "SO4"] *= 1.01
    with pytest.raises(MeqConsistencyError) as excinfo:
        verify_meq_consistency(source, units, meq)
    message = str(excinfo.value)
    assert "SO₄²⁻" in message or "SO4" in message
    assert "差值" in message


def test_cbe_notes_passthrough_with_verified_entry():
    source, units, meq = make_pair()
    result = compute_cbe_verified(source, units, meq)
    assert isinstance(cbe_notes(result.cbe), tuple)