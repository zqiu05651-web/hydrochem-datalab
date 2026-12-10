"""正式计算门禁测试：上下文必填 + 未确认事项阻止计算。"""

from __future__ import annotations

import pandas as pd
import pytest

import core.consistency as consistency_module
from core.consistency import (
    MissingContextError,
    UnconfirmedIssueError,
    compute_cbe_verified,
    unsafe_compute_cbe_for_tests,
    verify_meq_consistency,
)
from core.units import convert_dataframe
from detection_report import ConfirmationItem, DetectionReport
from trace import TraceTable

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


def _inputs():
    source = pd.DataFrame([dict(GOLDEN)], index=["D01"])
    units = {ion: "mg/L" for ion in GOLDEN}
    meq = convert_dataframe(source, units, "meq/L")
    return source, units, meq


def _empty_trace() -> TraceTable:
    return TraceTable(records=())


def _covering(meq) -> TraceTable:
    from _trace_fixtures import covering_trace_table

    return covering_trace_table(meq)


# =====================================================================
# 上下文必填
# =====================================================================
def test_verify_requires_trace_table():
    source, units, meq = _inputs()
    with pytest.raises(MissingContextError) as excinfo:
        verify_meq_consistency(source, units, meq)
    assert "trace_table" in str(excinfo.value)


def test_verify_requires_detection_report():
    source, units, meq = _inputs()
    with pytest.raises(MissingContextError) as excinfo:
        verify_meq_consistency(source, units, meq, trace_table=_empty_trace())
    assert "detection_report" in str(excinfo.value)


def test_none_context_is_rejected():
    source, units, meq = _inputs()
    with pytest.raises(MissingContextError):
        verify_meq_consistency(
            source, units, meq, trace_table=None, detection_report=DetectionReport()
        )
    with pytest.raises(MissingContextError):
        verify_meq_consistency(
            source, units, meq, trace_table=_empty_trace(), detection_report=None
        )


def test_compute_requires_both_contexts():
    source, units, meq = _inputs()
    with pytest.raises(MissingContextError):
        compute_cbe_verified(source, units, meq)
    with pytest.raises(MissingContextError):
        compute_cbe_verified(source, units, meq, trace_table=_empty_trace())


# =====================================================================
# 未确认事项
# =====================================================================
@pytest.mark.parametrize(
    "error_type, ion, keyword",
    [
        ("DUPLICATE_SAMPLE_ION", "Na", "重复"),
        ("FORMULA_DERIVED", "Na", "公式"),
        ("UNIT_MISSING", "Cl", "单位"),
        ("UNIT_UNSUPPORTED", "SO4", "单位"),
        ("K_NA_COMBINED", "Na", "K+Na"),
    ],
)
def test_unconfirmed_items_block_verification(error_type, ion, keyword):
    source, units, meq = _inputs()
    report = DetectionReport()
    report.add(
        ConfirmationItem(
            error_type=error_type,
            message=f"{keyword}问题未确认（测试）",
            sheet="Sheet1",
            sample_id="D01",
            ion=ion,
        )
    )
    with pytest.raises(UnconfirmedIssueError) as excinfo:
        verify_meq_consistency(
            source, units, meq, trace_table=_covering(meq), detection_report=report
        )
    assert keyword in str(excinfo.value)
    assert report.requires_manual_confirmation is True


def test_unconfirmed_items_block_compute_without_calling_cbe(monkeypatch):
    source, units, meq = _inputs()
    report = DetectionReport()
    report.add(
        ConfirmationItem(
            error_type="FORMULA_DERIVED",
            message="由公式派生，需用户确认依据",
            sheet="Sheet1",
            sample_id="D01",
            ion="Na",
        )
    )
    called = []
    monkeypatch.setattr(
        consistency_module,
        "compute_cbe",
        lambda *args, **kwargs: called.append(1) or (_ for _ in ()).throw(
            AssertionError("未确认前不得调用 compute_cbe")
        ),
    )
    with pytest.raises(UnconfirmedIssueError):
        compute_cbe_verified(
            source, units, meq, trace_table=_covering(meq), detection_report=report
        )
    assert called == []


def test_all_items_resolved_allows_formal_entry():
    source, units, meq = _inputs()
    report = DetectionReport()
    report.add(
        ConfirmationItem(
            error_type="FORMULA_DERIVED",
            message="公式派生（测试）",
            sheet="Sheet1",
            sample_id="D01",
            ion="Na",
        )
    )
    report.add(
        ConfirmationItem(
            error_type="K_NA_COMBINED",
            message="K+Na（测试）",
            sheet="Sheet1",
            sample_id="D01",
            ion="Na",
        )
    )
    assert report.mark_resolved(
        sheet="Sheet1",
        sample_id="D01",
        ion="Na",
        error_type="FORMULA_DERIVED",
        confirmed_by="测试用户",
        note="已核对原始记录",
    )
    assert report.mark_resolved(
        sheet="Sheet1",
        sample_id="D01",
        ion="Na",
        error_type="K_NA_COMBINED",
        confirmed_by="测试用户",
        note="按 Na 处理",
    )
    assert report.requires_manual_confirmation is False

    result = compute_cbe_verified(
        source, units, meq, trace_table=_covering(meq), detection_report=report
    )
    assert float(result.cbe.loc["D01", "cbe_pct"]) == pytest.approx(-1.1786, abs=1e-4)
    assert result.verification.n_samples == 1


# =====================================================================
# 仅测试用的 unsafe 入口
# =====================================================================
def test_unsafe_entry_is_isolated_and_works():
    source, units, meq = _inputs()
    result = unsafe_compute_cbe_for_tests(meq)
    assert float(result.loc["D01", "cbe_pct"]) == pytest.approx(-1.1786, abs=1e-4)
    assert "禁止业务代码调用，仅用于隔离测试" in (
        unsafe_compute_cbe_for_tests.__doc__ or ""
    )