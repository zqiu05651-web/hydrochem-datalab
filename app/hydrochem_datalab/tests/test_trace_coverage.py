"""追溯覆盖门禁：空表、缺离子、缺样品、重复、未确认项、完整覆盖。"""

from __future__ import annotations

import pandas as pd
import pytest

import core.consistency as consistency_module
from _trace_fixtures import covering_trace_table
from core.consistency import (
    TraceCoverageError,
    UnconfirmedIssueError,
    compute_cbe_verified,
    verify_meq_consistency,
)
from core.units import convert_dataframe
from detection_report import ConfirmationItem, DetectionReport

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


def _inputs(samples=("D01",)):
    source = pd.DataFrame([dict(GOLDEN) for _ in samples], index=list(samples))
    units = {ion: "mg/L" for ion in GOLDEN}
    meq = convert_dataframe(source, units, "meq/L")
    return source, units, meq


def _no_cbe(monkeypatch):
    called = []
    monkeypatch.setattr(
        consistency_module,
        "compute_cbe",
        lambda *args, **kwargs: called.append(1) or (_ for _ in ()).throw(
            AssertionError("门禁失败时不得调用 compute_cbe")
        ),
    )
    return called


def test_empty_trace_table_is_rejected(monkeypatch):
    source, units, meq = _inputs()
    called = _no_cbe(monkeypatch)

    with pytest.raises(TraceCoverageError) as excinfo:
        compute_cbe_verified(
            source,
            units,
            meq,
            trace_table=covering_trace_table(meq, drop={(s, i) for s in meq.index for i in GOLDEN}),
            detection_report=DetectionReport(),
        )
    assert "缺失" in str(excinfo.value)
    assert called == []


def test_missing_one_ion_is_reported(monkeypatch):
    source, units, meq = _inputs()
    called = _no_cbe(monkeypatch)
    trace = covering_trace_table(meq, drop={("D01", "Cl")})

    with pytest.raises(TraceCoverageError) as excinfo:
        compute_cbe_verified(
            source, units, meq, trace_table=trace, detection_report=DetectionReport()
        )
    error = excinfo.value
    assert ("D01", "Cl") in error.missing
    assert "Cl" in str(error)
    assert called == []


def test_missing_one_sample_is_reported(monkeypatch):
    source, units, meq = _inputs(samples=("D01", "D02"))
    called = _no_cbe(monkeypatch)
    trace = covering_trace_table(meq, drop={("D02", ion) for ion in GOLDEN})

    with pytest.raises(TraceCoverageError) as excinfo:
        compute_cbe_verified(
            source, units, meq, trace_table=trace, detection_report=DetectionReport()
        )
    missing = excinfo.value.missing
    assert ("D02", "Na") in missing
    assert all(sample == "D02" for sample, _ in missing)
    assert called == []


def test_duplicate_trace_records_are_rejected(monkeypatch):
    source, units, meq = _inputs()
    called = _no_cbe(monkeypatch)
    trace = covering_trace_table(meq, duplicate={("D01", "Na")})

    with pytest.raises(TraceCoverageError) as excinfo:
        compute_cbe_verified(
            source, units, meq, trace_table=trace, detection_report=DetectionReport()
        )
    assert ("D01", "Na", 2) in excinfo.value.duplicates
    assert called == []


def test_unresolved_report_item_is_rejected(monkeypatch):
    source, units, meq = _inputs()
    called = _no_cbe(monkeypatch)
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
    with pytest.raises(UnconfirmedIssueError):
        compute_cbe_verified(
            source,
            units,
            meq,
            trace_table=covering_trace_table(meq),
            detection_report=report,
        )
    assert called == []


def test_full_coverage_allows_computation():
    source, units, meq = _inputs()
    result = compute_cbe_verified(
        source,
        units,
        meq,
        trace_table=covering_trace_table(meq),
        detection_report=DetectionReport(),
    )
    assert float(result.cbe.loc["D01", "cbe_pct"]) == pytest.approx(-1.1786, abs=1e-4)
    assert result.verification.n_samples == 1


def test_verification_entry_also_checks_coverage():
    source, units, meq = _inputs()
    empty = covering_trace_table(meq, drop={("D01", ion) for ion in GOLDEN})
    with pytest.raises(TraceCoverageError):
        verify_meq_consistency(
            source, units, meq, trace_table=empty, detection_report=DetectionReport()
        )