from __future__ import annotations

from dataclasses import replace
import hashlib

import pandas as pd
import pytest

from core.cbe import compute_cbe
from core.cleaning import clean_records
from core.consistency import UnconfirmedIssueError, compute_cbe_verified
from core.diagnostics import DiagnosticReport, run_diagnostics
from core.quality_control import QualityFinding, QualityReport
from core.quality_control import run_quality_checks
from core.quality_control_rules import HCO3_TDS_COEFFICIENT, RULE_VERSION
from core.units import convert_dataframe
from detection_report import DetectionReport
from tests._trace_fixtures import covering_trace_table
from tests.test_cbe import GOLDEN_A_MG


INPUT_SHA = hashlib.sha256(b"stage3b-diagnostic-synthetic-source").hexdigest()


def _finding(
    *,
    finding_id="qf-1",
    rule_id="ph_range",
    rule_version=RULE_VERSION,
    severity="warning",
    observed_value=4.2,
    threshold=(5.0, 10.0),
    sample_id="S01",
    field="pH",
    finding_type="ph_screening_range",
    status="detected",
    evidence=None,
    trace_ids=("src:Sheet1!B5",),
):
    return QualityFinding(
        finding_id=finding_id,
        rule_id=rule_id,
        rule_version=rule_version,
        severity=severity,
        observed_value=observed_value,
        threshold=threshold,
        evidence=evidence or {"raw_value": observed_value, "unit": "pH"},
        message="合成测试触发的质量发现。",
        sample_id=sample_id,
        field=field,
        finding_type=finding_type,
        basis="合成规则依据。",
        applicability_limitations="仅用于合成测试。",
        run_id="qc-run-1",
        status=status,
        trace_ids=trace_ids,
    )


def _report(*findings, input_sha=INPUT_SHA):
    return QualityReport(
        run_id="qc-run-1",
        input_file_sha256=input_sha,
        findings=tuple(findings),
        thresholds={},
        rule_catalog={},
        generated_at="2026-11-25T00:00:00+00:00",
    )


def test_rule_diagnosis_carries_trigger_observed_data_evidence_and_limits():
    source = _finding(evidence={"raw_value": "4.2", "unit": None, "trace": "src:Sheet1!B5"})
    report_before = source.to_dict()
    diagnostic = run_diagnostics(_report(source))

    assert len(diagnostic.findings) == 1
    result = diagnostic.findings[0]
    assert result.diagnostic_type == "ph_range"
    assert result.classification == "rule_anomaly"
    assert result.sample_id == "S01"
    assert result.trigger_conditions == (
        "rule_id=ph_range",
        f"rule_version={RULE_VERSION}",
        "finding_type=ph_screening_range",
        "severity=warning",
        "status=detected",
    )
    assert result.observed_data["observed_value"] == pytest.approx(4.2)
    assert result.observed_data["threshold"] == [5.0, 10.0]
    assert result.evidence["raw_value"] == "4.2"
    assert result.source_finding_ids == ("qf-1",)
    assert result.trace_ids == ("src:Sheet1!B5",)
    assert result.confidence == "medium"
    assert result.cause_status == "hypothesis_requires_manual_review"
    assert all("可能" in cause or "需要" in cause for cause in result.possible_causes)
    assert any("核对" in suggestion for suggestion in result.review_suggestions)
    assert "地质成因" in result.applicability_limits[-1]
    assert source.to_dict() == report_before


def test_unresolved_bdl_is_reported_as_a_recorded_state_without_guessing():
    source = _finding(
        rule_id="bdl_handling",
        severity="error",
        observed_value="unknown_limit",
        threshold=None,
        field="HCO3",
        finding_type="bdl_requires_confirmation",
        status="unresolved",
        evidence={"raw_text": "<检出限", "analysis_value": None, "detection_limit": None},
        trace_ids=("src:地下水!C6",),
    )
    report_before = source.to_dict()
    result = run_diagnostics(_report(source)).findings[0]

    assert result.classification == "recorded_state"
    assert result.observed_data["source_status"] == "unresolved"
    assert result.evidence["raw_text"] == "<检出限"
    assert result.evidence["analysis_value"] is None
    assert result.possible_causes
    assert result.cause_status == "hypothesis_requires_manual_review"
    assert "检出限" in result.possible_causes[0]
    assert source.to_dict() == report_before


def test_recorded_numeric_bdl_replacement_is_a_recorded_state_for_manual_review():
    source = _finding(
        rule_id="bdl_handling",
        severity="info",
        observed_value=0.025,
        threshold=None,
        field="Na",
        finding_type="bdl_replacement_recorded",
        status="detected",
        evidence={
            "raw_text": "<0.05",
            "analysis_value": 0.025,
            "bdl_replacement_value": 0.025,
            "is_bdl_replacement": True,
            "method": "half_detection_limit",
        },
    )

    result = run_diagnostics(_report(source)).findings[0]

    assert result.classification == "recorded_state"
    assert result.observed_data["finding_type"] == "bdl_replacement_recorded"
    assert result.cause_status == "hypothesis_requires_manual_review"
    assert result.possible_causes == ()
    assert "检出限信息不足" not in result.conclusion
    assert result.review_suggestions == ("核对已记录的 BDL 处理方式是否符合项目规则。",)
    assert result.evidence["is_bdl_replacement"] is True


def test_unresolved_bdl_is_not_mistaken_for_a_recorded_replacement():
    source = _finding(
        rule_id="bdl_handling",
        severity="error",
        observed_value="unknown_limit",
        threshold=None,
        field="HCO3",
        finding_type="bdl_requires_confirmation",
        status="unresolved",
        evidence={"raw_text": "<检出限", "analysis_value": None, "detection_limit": None},
    )

    result = run_diagnostics(_report(source)).findings[0]

    assert result.classification == "recorded_state"
    assert result.observed_data["source_status"] == "unresolved"
    assert result.observed_data["finding_type"] == "bdl_requires_confirmation"
    assert "已记录 BDL 处理方式" not in result.conclusion
    assert "检出限" in result.possible_causes[0]
    assert result.cause_status == "hypothesis_requires_manual_review"


def test_not_assessable_finding_remains_not_assessable():
    source = _finding(
        rule_id="unit_assessment",
        severity="not_assessable",
        observed_value=None,
        threshold="convertible to mg/L",
        field="Na",
        finding_type="unit_missing_or_unconvertible",
        status="not_assessable",
        evidence={"unit": None},
    )

    result = run_diagnostics(_report(source)).findings[0]
    assert result.classification == "not_assessable"
    assert result.confidence == "not_assessable"
    assert result.possible_causes == ()
    assert result.evidence == {"unit": None}


def test_raw_corrected_difference_is_only_a_recorded_observation():
    source = _finding(
        rule_id="raw_corrected_difference",
        severity="info",
        observed_value=20.0,
        threshold=None,
        field="Na@raw->corrected",
        finding_type="raw_corrected_pair_difference",
        evidence={"raw_value": 100.0, "corrected_value": 120.0, "difference": 20.0},
        trace_ids=("src:Raw!B6", "src:Corrected!B6"),
    )

    result = run_diagnostics(_report(source)).findings[0]
    assert result.classification == "recorded_state"
    assert result.observed_data["threshold"] is None
    assert result.evidence["difference"] == pytest.approx(20.0)
    assert "不表示错误或显著性" in result.conclusion
    assert result.cause_status == "hypothesis_requires_manual_review"


def test_source_trace_ids_participate_in_stable_diagnostic_identity():
    source = _finding(trace_ids=("src:Sheet1!B5",))
    changed_trace = replace(source, trace_ids=("src:Sheet1!B6",))

    first = run_diagnostics(_report(source)).findings[0]
    second = run_diagnostics(_report(changed_trace)).findings[0]
    assert first.diagnostic_id != second.diagnostic_id


@pytest.mark.parametrize(
    ("rule_id", "diagnostic_type"),
    [
        ("sample_id_integrity", "sample_identifier_integrity"),
        ("required_ion_presence", "required_ion_presence"),
        ("concentration_value", "ion_concentration_value"),
        ("unit_assessment", "unit_assessment"),
        ("ph_range", "ph_range"),
        ("tds_ion_sum", "tds_ion_sum_consistency"),
        ("tds_ec_ratio", "tds_ec_ratio"),
        ("ec_cation_ratio", "ec_cation_ratio"),
        ("cbe_status", "cbe_status"),
        ("mad_outlier", "statistical_outlier"),
        ("bdl_handling", "bdl_handling_status"),
        ("duplicate_resolution", "duplicate_resolution_status"),
        ("trace_completeness", "trace_completeness"),
        ("formula_pairing_integrity", "formula_pairing_integrity"),
        ("raw_corrected_difference", "raw_corrected_difference"),
    ],
)
def test_every_stage3a_rule_has_a_registered_stage3b_diagnostic(rule_id, diagnostic_type):
    result = run_diagnostics(_report(_finding(rule_id=rule_id))).findings[0]
    assert result.diagnostic_type == diagnostic_type
    assert result.source_finding_ids == ("qf-1",)
    assert result.observed_data["rule_id"] == rule_id


def test_golden_samples_a_and_b_are_diagnosed_from_existing_verified_cbe_results():
    units = {ion: "mg/L" for ion in GOLDEN_A_MG}
    rows = {"A": dict(GOLDEN_A_MG), "B": {**GOLDEN_A_MG, "Na": 300.0}}
    for sample_id, row in rows.items():
        tds = sum(value for ion, value in row.items() if ion != "HCO3") + HCO3_TDS_COEFFICIENT * row["HCO3"]
        row["pH"] = 7.0
        row["TDS"] = tds
        row["EC"] = row["TDS"] / 0.65
    source = pd.DataFrame.from_dict(rows, orient="index")
    input_sha = hashlib.sha256(b"stage3b-golden-samples").hexdigest()
    ion_source = source.loc[:, list(GOLDEN_A_MG)]
    meq = convert_dataframe(ion_source, units, "meq/L")
    traces = covering_trace_table(meq, file_sha256=input_sha)
    detections = DetectionReport()
    source_before = source.copy(deep=True)
    cbe = compute_cbe_verified(ion_source, units, meq, trace_table=traces, detection_report=detections)
    assert cbe.cbe.loc["A", "cbe_pct"] == pytest.approx(-1.1786, abs=0.01)
    assert cbe.cbe.loc["B", "cbe_pct"] == pytest.approx(31.2389, abs=0.01)

    quality = run_quality_checks(
        source,
        input_file_sha256=input_sha,
        units_map={**units, "pH": None, "TDS": "mg/L", "EC": "uS/cm"},
        water_types={"A": "groundwater", "B": "groundwater"},
        cbe_result=cbe,
        trace_table=traces,
        detection_report=detections,
    )
    diagnoses = run_diagnostics(quality)
    by_sample = {
        (item.sample_id, item.diagnostic_type): item
        for item in diagnoses.findings
        if item.diagnostic_type == "cbe_status"
    }

    assert cbe.cbe.loc["A", "status"] == "合格"
    assert cbe.cbe.loc["B", "status"] == "不合格"
    assert ("A", "cbe_status") not in by_sample
    assert by_sample[("B", "cbe_status")].observed_data["observed_value"] == pytest.approx(31.2389, abs=0.01)
    assert by_sample[("B", "cbe_status")].classification == "rule_anomaly"
    pd.testing.assert_frame_equal(source, source_before)


@pytest.mark.parametrize(
    ("rule_id", "rule_version"),
    [("future_rule", RULE_VERSION), ("ph_range", "99.0")],
)
def test_unsupported_rule_or_version_is_preserved_as_not_assessable(rule_id, rule_version):
    source = _finding(rule_id=rule_id, rule_version=rule_version)
    result = run_diagnostics(_report(source)).findings[0]

    assert result.classification == "not_assessable"
    assert result.diagnostic_type == "unsupported_quality_finding"
    assert result.source_finding_ids == (source.finding_id,)
    assert result.evidence == source.evidence
    assert "未支持" in result.conclusion
    assert result.possible_causes == ()


def test_two_assessable_findings_cooccur_without_asserting_causation():
    first = _finding(finding_id="qf-ph", rule_id="ph_range", field="pH")
    second = _finding(
        finding_id="qf-concentration",
        rule_id="concentration_value",
        field="Na",
        finding_type="negative_concentration",
        severity="error",
        status="detected",
        observed_value=-1.0,
    )
    quality = _report(first, second)
    quality_before = quality.to_dict()
    report = run_diagnostics(quality)

    cooccurrence = next(item for item in report.findings if item.diagnostic_type == "sample_issue_cooccurrence")
    assert cooccurrence.sample_id == "S01"
    assert cooccurrence.classification == "recorded_state"
    assert cooccurrence.source_finding_ids == ("qf-concentration", "qf-ph")
    assert cooccurrence.observed_data["finding_count"] == 2
    assert "不表示存在因果关系" in cooccurrence.conclusion
    assert cooccurrence.possible_causes == ()
    assert quality.to_dict() == quality_before


def test_two_not_assessable_findings_do_not_cooccur():
    first = _finding(
        finding_id="qf-unit",
        rule_id="unit_assessment",
        field="Na",
        finding_type="unit_missing_or_unconvertible",
        severity="not_assessable",
        status="not_assessable",
        observed_value=None,
    )
    second = _finding(
        finding_id="qf-ec",
        rule_id="ec_cation_ratio",
        field="EC",
        finding_type="ec_missing_or_invalid",
        severity="not_assessable",
        status="not_assessable",
        observed_value=None,
    )

    report = run_diagnostics(_report(first, second))

    assert len(report.findings) == 2
    assert all(item.classification == "not_assessable" for item in report.findings)
    assert not any(item.diagnostic_type == "sample_issue_cooccurrence" for item in report.findings)


def test_assessable_and_not_assessable_findings_do_not_cooccur():
    assessable = _finding(finding_id="qf-ph", rule_id="ph_range", field="pH")
    not_assessable = _finding(
        finding_id="qf-unit",
        rule_id="unit_assessment",
        field="Na",
        finding_type="unit_missing_or_unconvertible",
        severity="not_assessable",
        status="not_assessable",
        observed_value=None,
    )
    quality = _report(assessable, not_assessable)
    original_findings = tuple(item.to_dict() for item in quality.findings)

    report = run_diagnostics(quality)

    assert len(report.findings) == 2
    assert {item.classification for item in report.findings} == {"rule_anomaly", "not_assessable"}
    assert not any(item.diagnostic_type == "sample_issue_cooccurrence" for item in report.findings)
    assert tuple(item.to_dict() for item in quality.findings) == original_findings


def test_empty_report_is_valid_and_round_trip_keeps_report_shape():
    first = run_diagnostics(_report())
    second = DiagnosticReport.from_dict(first.to_dict())
    repeated = run_diagnostics(_report())

    assert first.findings == ()
    assert second.to_dict() == first.to_dict()
    assert first.run_id != repeated.run_id
    assert first.input_file_sha256 == INPUT_SHA


def test_stable_diagnostic_ids_are_separate_from_execution_run_ids():
    finding = _finding()
    first = run_diagnostics(_report(finding))
    second = run_diagnostics(_report(finding))
    changed_version = run_diagnostics(_report(replace(finding, rule_version="1.0.9")))
    changed_sha = run_diagnostics(_report(finding, input_sha=hashlib.sha256(b"other").hexdigest()))

    assert first.findings[0].diagnostic_id == second.findings[0].diagnostic_id
    assert first.run_id != second.run_id
    assert first.findings[0].diagnostic_id != changed_version.findings[0].diagnostic_id
    assert first.findings[0].diagnostic_id != changed_sha.findings[0].diagnostic_id


def test_different_sample_field_or_source_finding_produces_distinct_identity():
    base = _finding()
    base_id = run_diagnostics(_report(base)).findings[0].diagnostic_id
    changed_sample = run_diagnostics(_report(replace(base, sample_id="S02"))).findings[0].diagnostic_id
    changed_field = run_diagnostics(_report(replace(base, field="EC"))).findings[0].diagnostic_id
    changed_source = run_diagnostics(_report(replace(base, finding_id="qf-other"))).findings[0].diagnostic_id

    assert len({base_id, changed_sample, changed_field, changed_source}) == 4


def test_input_validation_rejects_wrong_type_and_invalid_sha():
    with pytest.raises(TypeError, match="QualityReport"):
        run_diagnostics({})
    with pytest.raises(ValueError, match="SHA256"):
        run_diagnostics(_report(_finding(), input_sha="not-a-hash"))


def test_diagnostic_run_cannot_change_unconfirmed_bdl_gate_or_source_data():
    ions = ("Na", "K", "Ca", "Mg", "HCO3", "Cl", "SO4", "NO3", "F")
    units = {ion: "mg/L" for ion in ions}
    source = pd.DataFrame(
        [{"Na": 100.0, "K": 5.0, "Ca": 60.0, "Mg": 20.0, "HCO3": 300.0, "Cl": 90.0, "SO4": 80.0, "NO3": 10.0, "F": 1.0}],
        index=["S01"],
    )
    meq = convert_dataframe(source, units, "meq/L")
    traces = covering_trace_table(meq, file_sha256=INPUT_SHA)
    detections = DetectionReport()
    bdl_trace_id = next(record.trace_id for record in traces.records if record.ion == "HCO3")
    records = tuple(
        replace(record, raw_text="<检出限", parsed_value=None, parse_status="non_numeric")
        if record.ion == "HCO3" else record
        for record in traces.records
    )
    traces = type(traces)(records=records, duplicates=traces.duplicates, resolutions=traces.resolutions, file_sha256=traces.file_sha256)
    clean_records(traces, detection_report=detections)
    assert any(bdl_trace_id in item.conflicting_trace_ids for item in detections.unresolved_items)
    source_before = source.copy(deep=True)
    meq_before = meq.copy(deep=True)
    traces_before = traces.to_dataframe().copy(deep=True)
    detection_before = detections.to_dict()

    def gate_outcome():
        try:
            return compute_cbe_verified(source, units, meq, trace_table=traces, detection_report=detections)
        except Exception as exc:
            return type(exc), str(exc)

    before = gate_outcome()
    assert before[0] is UnconfirmedIssueError
    qc_finding = _finding(
        finding_id="qf-bdl",
        rule_id="bdl_handling",
        severity="error",
        observed_value="unknown_limit",
        threshold=None,
        field="HCO3",
        finding_type="bdl_requires_confirmation",
        status="unresolved",
        evidence={"event_id": detections.unresolved_items[0].event_id, "raw_text": "<检出限"},
        trace_ids=(bdl_trace_id,),
    )
    report = _report(qc_finding)
    report_before = report.to_dict()
    diagnosis = run_diagnostics(report)
    after = gate_outcome()

    assert diagnosis.findings[0].classification == "recorded_state"
    assert after[0] is before[0]
    assert after[1] == before[1]
    pd.testing.assert_frame_equal(source, source_before)
    pd.testing.assert_frame_equal(meq, meq_before)
    pd.testing.assert_frame_equal(traces.to_dataframe(), traces_before)
    assert detections.to_dict() == detection_before
    assert report.to_dict() == report_before
