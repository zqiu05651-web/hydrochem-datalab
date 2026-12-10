from __future__ import annotations

import hashlib
import inspect
from dataclasses import replace

import pandas as pd
import pytest

from core.cleaning import clean_records
from core.consistency import TraceCoverageError, UnconfirmedIssueError, compute_cbe_verified
from core.quality_control import QualityReport, run_quality_checks
from core.units import convert_dataframe
from detection_report import DetectionReport
from _trace_fixtures import covering_trace_table


IONS = ("Na", "K", "Ca", "Mg", "HCO3", "Cl", "SO4", "NO3", "F")
UNITS = {ion: "mg/L" for ion in IONS}
INPUT_SHA = hashlib.sha256(b"stage3a-gate-isolation").hexdigest()


def _inputs(*, ph=7.0, duplicate=False):
    source = pd.DataFrame([{
        "Na": 100.0, "K": 5.0, "Ca": 60.0, "Mg": 20.0,
        "HCO3": 300.0, "Cl": 90.0, "SO4": 80.0, "NO3": 10.0, "F": 1.0,
        "pH": ph, "TDS": 500.0, "EC": 700.0,
    }], index=["S01"])
    meq = convert_dataframe(source.loc[:, list(IONS)], UNITS, "meq/L")
    traces = covering_trace_table(meq, file_sha256=INPUT_SHA, duplicate={("S01", "Na")} if duplicate else set())
    return source, meq, traces


def _gate_outcome(source, meq, traces, report):
    try:
        result = compute_cbe_verified(source.loc[:, list(IONS)], UNITS, meq, trace_table=traces, detection_report=report)
    except Exception as exc:
        return type(exc), str(exc)
    return type(result), result.cbe.copy(deep=True)


def _run_qc(source, cbe_result=None, detection_report=None, trace_table=None):
    return run_quality_checks(
        source,
        input_file_sha256=INPUT_SHA,
        units_map={**UNITS, "TDS": "mg/L", "EC": "uS/cm"},
        water_types={"S01": "groundwater"},
        cbe_result=cbe_result,
        detection_report=detection_report,
        trace_table=trace_table,
    )


def test_computability_is_identical_before_and_after_qc_report():
    source, meq, traces = _inputs(ph=4.0)
    report = DetectionReport()
    source_before = source.copy(deep=True)
    meq_before = meq.copy(deep=True)
    report_before = report.to_dict()
    traces_before = traces.to_dataframe().copy(deep=True)

    before = _gate_outcome(source, meq, traces, report)
    assert before[0] is not Exception
    qc = _run_qc(source, detection_report=report, trace_table=traces)
    assert any(item.rule_id == "ph_range" and item.severity == "warning" for item in qc.findings)
    after = _gate_outcome(source, meq, traces, report)

    assert before[0] is after[0]
    pd.testing.assert_frame_equal(before[1], after[1])
    pd.testing.assert_frame_equal(source, source_before)
    pd.testing.assert_frame_equal(meq, meq_before)
    pd.testing.assert_frame_equal(traces.to_dataframe(), traces_before)
    assert report.to_dict() == report_before


@pytest.mark.parametrize(
    ("blocked_kind", "expected_exception"),
    [
        ("bdl", UnconfirmedIssueError),
        ("unit", UnconfirmedIssueError),
        ("duplicate", TraceCoverageError),
    ],
)
def test_qc_does_not_resolve_or_override_existing_gate_state(blocked_kind, expected_exception):
    source, meq, traces = _inputs(duplicate=blocked_kind == "duplicate")
    report = DetectionReport()
    if blocked_kind == "bdl":
        source.loc["S01", "HCO3"] = 0.0
        meq = convert_dataframe(source.loc[:, list(IONS)], UNITS, "meq/L")
        traces = covering_trace_table(meq, file_sha256=INPUT_SHA)
        records = tuple(
            replace(record, raw_text="<检出限", parsed_value=None, parse_status="non_numeric")
            if record.ion == "HCO3" else record
            for record in traces.records
        )
        traces = type(traces)(records=records, duplicates=traces.duplicates, resolutions=traces.resolutions, file_sha256=traces.file_sha256)
        clean_records(traces, bdl_method=1, detection_report=report)
    elif blocked_kind == "unit":
        records = tuple(replace(record, raw_unit=None) if record.ion == "Na" else record for record in traces.records)
        traces = type(traces)(records=records, duplicates=traces.duplicates, resolutions=traces.resolutions, file_sha256=traces.file_sha256)
        clean_records(traces, detection_report=report)

    report_before = report.to_dict()
    traces_before = traces.to_dataframe().copy(deep=True)
    source_before = source.copy(deep=True)
    before = _gate_outcome(source, meq, traces, report)
    assert before[0] is expected_exception

    qc = _run_qc(source, detection_report=report, trace_table=traces)
    assert qc.findings
    after = _gate_outcome(source, meq, traces, report)
    assert after[0] is before[0]
    assert after[1] == before[1]
    assert report.to_dict() == report_before
    pd.testing.assert_frame_equal(traces.to_dataframe(), traces_before)
    pd.testing.assert_frame_equal(source, source_before)


def test_qc_findings_are_parallel_observations_not_permission_to_compute():
    source, meq, traces = _inputs(ph=15.0)
    report = DetectionReport()
    result_before = _gate_outcome(source, meq, traces, report)
    qc = _run_qc(source)
    assert any(item.rule_id == "ph_range" and item.severity == "error" for item in qc.findings)
    result_after = _gate_outcome(source, meq, traces, report)
    assert result_before[0] is result_after[0]
    pd.testing.assert_frame_equal(result_before[1], result_after[1])


def test_qc_can_read_detection_report_without_a_gate_control_surface():
    parameters = inspect.signature(run_quality_checks).parameters
    assert "detection_report" in parameters
    source, _, traces = _inputs()
    report = DetectionReport()
    before = report.to_dict()
    qc = _run_qc(source, detection_report=report, trace_table=traces)
    assert isinstance(report, DetectionReport)
    assert isinstance(qc, QualityReport)
    assert "detection_report" in parameters
    assert "mark_resolved" not in inspect.getsource(run_quality_checks)
    assert report.to_dict() == before
    assert not hasattr(qc, "is_ready_for_computation")
    assert not hasattr(qc, "blocking_reasons")

