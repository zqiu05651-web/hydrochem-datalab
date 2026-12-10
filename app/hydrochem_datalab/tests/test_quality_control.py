from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from core.consistency import VerifiedCBEResult, compute_cbe_verified
from core.quality_control import QualityControlConfig, run_quality_checks
from core.quality_control_rules import HCO3_TDS_COEFFICIENT
from core.units import convert_dataframe
from detection_report import ConfirmationItem, DetectionReport
from io_excel import read_workbook, sha256_of_file
from layout_detect import detect_layout
from trace import TraceTable


IONS = ("Na", "K", "Ca", "Mg", "HCO3", "Cl", "SO4", "NO3", "F")
ION_UNITS = {ion: "mg/L" for ion in IONS}
INPUT_SHA = hashlib.sha256(b"stage3a-synthetic").hexdigest()


def _frame(sample_ids=("S01",), *, scale=1.0, ph=7.0, tds=None, ec=100.0, ion_values=None):
    base = {ion: scale for ion in IONS}
    if ion_values:
        base.update(ion_values)
    tds_calc = sum(base[ion] for ion in IONS if ion != "HCO3") + HCO3_TDS_COEFFICIENT * base["HCO3"]
    rows = []
    for sample in sample_ids:
        rows.append({**base, "pH": ph, "TDS": tds_calc if tds is None else tds, "EC": ec})
    return pd.DataFrame(rows, index=list(sample_ids))


def _qc(data, *, water_types=None, cbe_result=None, config=None, units=None, input_sha=INPUT_SHA, cleaning_result=None, trace_table=None, detection_report=None, pairing_report=None):
    resolved_units = {**ION_UNITS, "TDS": "mg/L", "EC": "uS/cm"}
    if units:
        resolved_units.update(units)
    return run_quality_checks(
        data,
        input_file_sha256=input_sha,
        units_map=resolved_units,
        water_types=water_types or {str(sample): "groundwater" for sample in data.index},
        cbe_result=cbe_result,
        cleaning_result=cleaning_result,
        trace_table=trace_table,
        detection_report=detection_report,
        pairing_report=pairing_report,
        config=config,
    )


def _find(report, rule_id, sample_id="S01"):
    return [item for item in report.findings if item.rule_id == rule_id and item.sample_id == sample_id]


@pytest.mark.parametrize(
    ("ph", "expected"),
    [(-0.0001, "error"), (0.0, "warning"), (0.0001, "warning"),
     (4.9999, "warning"), (5.0, None), (5.0001, None),
     (9.9999, None), (10.0, None), (10.0001, "warning"),
     (13.9999, "warning"), (14.0, "warning"), (14.0001, "error")],
)
def test_ph_boundaries(ph, expected):
    report = _qc(_frame(ph=ph))
    findings = _find(report, "ph_range")
    assert ([item.severity for item in findings] or [None]) == [expected]
    if findings:
        assert findings[0].observed_value == pytest.approx(ph)
        assert findings[0].threshold in ([0.0, 14.0], [5.0, 10.0])


def test_ph_missing_is_not_assessable():
    data = _frame()
    data.loc["S01", "pH"] = None
    finding = _find(_qc(data), "ph_range")[0]
    assert finding.severity == "not_assessable"
    assert finding.finding_type == "missing_or_invalid_ph"


def test_normal_sample_has_no_error_or_warning_findings():
    ions = {ion: 0.0 for ion in IONS}
    ions.update({"Na": 100.0, "SO4": 200.0})
    data = _frame(ion_values=ions, tds=300.0, ec=300.0 / 0.65)
    result = _verified_cbe(data)
    assert result.cbe.loc["S01", "status"] == "合格"
    report = _qc(data, cbe_result=result)
    assert not [item for item in report.findings if item.severity in {"error", "warning"}]


def test_required_ion_missing_column_or_value_is_not_assessable():
    missing_column = _frame().drop(columns=["HCO3"])
    column_report = _qc(missing_column)
    assert any(item.rule_id == "required_ion_presence" and item.field == "HCO3" and item.finding_type == "missing_required_ion_column" for item in column_report.findings)
    assert next(item for item in column_report.findings if item.rule_id == "tds_ion_sum").severity == "not_assessable"

    missing_value = _frame()
    missing_value.loc["S01", "HCO3"] = None
    value_report = _qc(missing_value)
    assert any(item.rule_id == "required_ion_presence" and item.field == "HCO3" and item.finding_type == "required_ion_missing_concentration" for item in value_report.findings)


def test_missing_unit_is_not_guessed_for_tds_rule():
    report = _qc(_frame(), units={"Na": None})
    unit = next(item for item in report.findings if item.rule_id == "unit_assessment" and item.field == "Na")
    assert unit.severity == "not_assessable"
    assert unit.evidence["unit"] is None
    assert next(item for item in report.findings if item.rule_id == "tds_ion_sum").severity == "not_assessable"


@pytest.mark.parametrize(
    ("ratio", "expected"),
    [(0.9999, "warning"), (1.0, None), (1.0001, None),
     (1.1999, None), (1.2, None), (1.2001, "warning")],
)
def test_tds_ion_sum_ratio_boundaries(ratio, expected):
    base = _frame()
    ion_sum = sum(base.loc["S01", ion] for ion in IONS if ion != "HCO3") + HCO3_TDS_COEFFICIENT * base.loc["S01", "HCO3"]
    base.loc["S01", "TDS"] = ratio * ion_sum
    findings = _find(_qc(base), "tds_ion_sum")
    assert ([item.severity for item in findings] or [None]) == [expected]
    if findings:
        assert findings[0].observed_value == pytest.approx(ratio)
        assert findings[0].evidence["tds_calc_mg_L"] == pytest.approx(ion_sum)
        assert findings[0].evidence["ions"]["HCO3"]["unit"] == "mg/L"
        assert f"{HCO3_TDS_COEFFICIENT}*HCO3" in findings[0].evidence["formula"]


def test_tds_ion_sum_not_assessable_for_missing_ion_zero_sum_and_missing_tds():
    missing = _frame()
    missing.loc["S01", "HCO3"] = None
    assert _find(_qc(missing), "tds_ion_sum")[0].severity == "not_assessable"

    zero = _frame(ion_values={ion: 0.0 for ion in IONS}, tds=1.0)
    zero_finding = _find(_qc(zero), "tds_ion_sum")[0]
    assert zero_finding.severity == "not_assessable"
    assert zero_finding.finding_type == "tds_calc_zero_or_invalid"

    no_tds = _frame()
    no_tds.loc["S01", "TDS"] = None
    assert _find(_qc(no_tds), "tds_ion_sum")[0].severity == "not_assessable"


@pytest.mark.parametrize(
    ("ratio", "expected"),
    [(0.4999, "warning"), (0.5, "info"), (0.5001, "info"),
     (0.5499, "info"), (0.55, None), (0.5501, None),
     (0.7499, None), (0.75, None), (0.7501, "info"),
     (0.7999, "info"), (0.8, "info"), (0.8001, "warning")],
)
def test_tds_ec_warning_boundaries(ratio, expected):
    data = _frame(tds=ratio, ec=1.0)
    findings = _find(_qc(data), "tds_ec_ratio")
    assert ([item.severity for item in findings] or [None]) == [expected]
    if findings:
        assert findings[0].observed_value == pytest.approx(ratio)
        assert findings[0].threshold["reference"] == [0.55, 0.75]


def test_tds_ec_middle_guard_band_is_info_and_invalid_inputs_not_assessable():
    for ratio in (0.5001, 0.5499, 0.7501, 0.7999):
        finding = _find(_qc(_frame(tds=ratio, ec=1.0)), "tds_ec_ratio")[0]
        assert finding.severity == "info"
        assert finding.observed_value == pytest.approx(ratio)

    for ec in (None, 0.0, "invalid"):
        data = _frame(tds=10.0, ec=ec)
        assert _find(_qc(data), "tds_ec_ratio")[0].severity == "not_assessable"
    missing_tds = _frame(tds=None, ec=100.0)
    missing_tds.loc["S01", "TDS"] = None
    assert _find(_qc(missing_tds), "tds_ec_ratio")[0].severity == "not_assessable"


def _verified_cbe(data):
    units = dict(ION_UNITS)
    meq = convert_dataframe(data.loc[:, list(IONS)], units, "meq/L")
    trace_table = TraceTable(records=(), file_sha256=INPUT_SHA)
    # This utility deliberately builds complete source traces from the input rows.
    from _trace_fixtures import covering_trace_table

    trace_table = covering_trace_table(meq, file_sha256=INPUT_SHA)
    return compute_cbe_verified(data.loc[:, list(IONS)], units, meq, trace_table=trace_table, detection_report=DetectionReport())


@pytest.mark.parametrize("ratio", [0.8999, 0.9, 0.9001, 1.0999, 1.1, 1.1001])
def test_ec_cation_ratio_boundaries_read_existing_verified_cbe_sum(ratio):
    data = _frame(scale=100.0, ec=1.0)
    cbe_result = _verified_cbe(data)
    sum_c = float(cbe_result.cbe.loc["S01", "sum_cation"])
    data.loc["S01", "EC"] = 100.0 * sum_c / ratio
    finding = _find(_qc(data, cbe_result=cbe_result), "ec_cation_ratio")
    expected = "warning" if ratio < 0.9 or ratio > 1.1 else None
    assert ([item.severity for item in finding] or [None]) == [expected]
    if finding:
        assert finding[0].observed_value == pytest.approx(ratio)
        assert finding[0].evidence["sum_cation_meq_L_from_verified_cbe"] == pytest.approx(sum_c)


def test_ec_cation_ratio_requires_existing_result_and_high_ec_is_info():
    data = _frame(scale=10000.0, ec=10000.0)
    no_result = _find(_qc(data), "ec_cation_ratio")[0]
    assert no_result.severity == "not_assessable"
    assert no_result.finding_type == "verified_cation_sum_unavailable"

    cbe_result = _verified_cbe(data)
    sum_c = float(cbe_result.cbe.loc["S01", "sum_cation"])
    ratio = 0.8
    data.loc["S01", "EC"] = 100.0 * sum_c / ratio
    assert data.loc["S01", "EC"] > 5000
    high = _find(_qc(data, cbe_result=cbe_result), "ec_cation_ratio")[0]
    assert high.severity == "info"
    assert high.observed_value == pytest.approx(ratio)

    at_limit = data.copy(deep=True)
    at_limit.loc["S01", "EC"] = 5000.0
    boundary = _find(_qc(at_limit, cbe_result=cbe_result), "ec_cation_ratio")[0]
    assert boundary.severity == "warning"
    assert boundary.evidence["ec_uS_cm"] == pytest.approx(5000.0)


def test_tds_sum_converts_mixed_input_units_to_mg_l():
    data = _frame()
    data.loc["S01", "Na"] = 1.0
    unit_map = {"Na": "mmol/L"}
    report = _qc(data, units=unit_map)
    finding = next(item for item in report.findings if item.rule_id == "tds_ion_sum" and item.sample_id == "S01")
    assert finding.evidence["ions"]["Na"]["unit"] == "mmol/L"
    assert finding.evidence["ions"]["Na"]["mg_L"] == pytest.approx(22.99)


def test_existing_verified_cbe_status_is_reported_without_recomputing():
    fail_data = _frame(ion_values={"Na": 5000.0})
    fail_result = _verified_cbe(fail_data)
    assert fail_result.cbe.loc["S01", "status"] == "不合格"
    finding = next(item for item in _qc(fail_data, cbe_result=fail_result).findings if item.rule_id == "cbe_status")
    assert finding.severity == "error"
    assert finding.evidence["cbe_status"] == "不合格"
    assert finding.observed_value == pytest.approx(fail_result.cbe.loc["S01", "cbe_pct"])


def test_mad_groups_by_water_type_and_reports_sample_median_mad_and_z():
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 100.0]
    data = _frame(sample_ids=tuple(f"G{i}" for i in range(8)), ion_values={"Na": 1.0})
    data.loc[:, "Na"] = values
    grouped = {sample: "groundwater" for sample in data.index}
    findings = [item for item in _qc(data, water_types=grouped).findings if item.rule_id == "mad_outlier" and item.field == "Na" and item.finding_type == "mad_statistical_outlier"]
    assert len(findings) == 1
    finding = findings[0]
    assert finding.sample_id == "G7"
    assert finding.severity == "info"
    assert finding.message.startswith("Na 离群提示，非错误")
    assert finding.evidence["sample_count"] == 8
    assert finding.evidence["median"] == pytest.approx(4.5)
    assert finding.evidence["MAD"] == pytest.approx(2.0)
    assert finding.evidence["z_score"] == pytest.approx(0.6745 * (100 - 4.5) / 2.0)


def test_mad_small_water_type_groups_and_zero_mad_are_not_assessable():
    data = _frame(sample_ids=("G1", "G2", "G3", "G4", "S1", "S2", "S3", "S4"))
    data.loc[:, "Na"] = [1, 2, 3, 4, 100, 101, 102, 103]
    groups = {sample: ("groundwater" if sample.startswith("G") else "surface_water") for sample in data.index}
    findings = [item for item in _qc(data, water_types=groups).findings if item.rule_id == "mad_outlier" and item.field == "Na"]
    assert {item.finding_type for item in findings} == {
        "mad_insufficient_samples:groundwater", "mad_insufficient_samples:surface_water"
    }
    assert {item.evidence["water_type"] for item in findings} == {"groundwater", "surface_water"}

    repeated = _frame(sample_ids=tuple(f"S{i}" for i in range(8)))
    zero_mad = [item for item in _qc(repeated).findings if item.rule_id == "mad_outlier" and item.field == "Na"]
    assert zero_mad[0].severity == "not_assessable"
    assert zero_mad[0].finding_type == "mad_zero_or_invalid:groundwater"


def test_finding_ids_are_stable_and_run_ids_are_independent(monkeypatch):
    data = _frame(ph=4.0)
    first, second = _qc(data), _qc(data)
    first_finding = _find(first, "ph_range")[0]
    second_finding = _find(second, "ph_range")[0]
    assert first_finding.finding_id == second_finding.finding_id
    assert first.run_id != second.run_id
    assert first_finding.finding_id.startswith("qf-")

    import core.quality_control as qc_module

    monkeypatch.setattr(qc_module, "RULE_VERSION", "1.0.1")
    changed_rule = _qc(data)
    changed_finding = _find(changed_rule, "ph_range")[0]
    assert changed_finding.finding_id != first_finding.finding_id

    changed_source = _qc(data, input_sha=hashlib.sha256(b"other-input").hexdigest())
    assert _find(changed_source, "ph_range")[0].finding_id != first_finding.finding_id

    other_sample = _qc(_frame(sample_ids=("S02",), ph=4.0))
    assert _find(other_sample, "ph_range", "S02")[0].finding_id != first_finding.finding_id
    negative_na = _qc(_frame(ion_values={"Na": -1.0}))
    na_finding = next(item for item in negative_na.findings if item.rule_id == "concentration_value" and item.field == "Na")
    assert na_finding.finding_id != first_finding.finding_id
    same_sample_different_field = _qc(_frame(ph=4.0, ion_values={"Na": -1.0}))
    ph_finding = next(item for item in same_sample_different_field.findings if item.rule_id == "ph_range" and item.sample_id == "S01")
    na_field_finding = next(item for item in same_sample_different_field.findings if item.rule_id == "concentration_value" and item.field == "Na")
    assert ph_finding.finding_id != na_field_finding.finding_id


def test_stable_finding_identity_changes_when_only_field_or_issue_type_changes():
    from core.quality_control import _stable_finding_id

    identity = ("rule", "1.0.0", INPUT_SHA, "S01", "Na", "negative_value")
    baseline = _stable_finding_id(*identity)
    changed_field = _stable_finding_id(*identity[:4], "K", identity[5])
    changed_issue = _stable_finding_id(*identity[:5], "non_numeric_value")
    assert changed_field != baseline
    assert changed_issue != baseline


def test_configured_rule_threshold_changes_boundary():
    data = _frame(ph=4.5)
    default = _find(_qc(data), "ph_range")
    relaxed = _find(_qc(data, config=QualityControlConfig(ph_warning_low=4.0)), "ph_range")
    assert default[0].severity == "warning"
    assert relaxed == []


def test_generic_sample_and_concentration_findings_do_not_change_data():
    data = _frame(sample_ids=("", "DUP", "DUP"), ion_values={"Na": -1.0})
    original = data.copy(deep=True)
    report = _qc(data)
    types = {item.finding_type for item in report.findings}
    assert "missing_sample_id" in types
    assert "duplicate_sample_id" in types
    assert "negative_concentration" in types
    pd.testing.assert_frame_equal(data, original)


def test_nonnumeric_concentration_is_error_and_is_not_rewritten():
    data = _frame()
    data["Na"] = data["Na"].astype(object)
    data.loc["S01", "Na"] = "not-a-number"
    original = data.copy(deep=True)
    finding = next(item for item in _qc(data).findings if item.rule_id == "concentration_value" and item.field == "Na")
    assert finding.severity == "error"
    assert finding.finding_type == "non_numeric_concentration"
    assert finding.observed_value == "not-a-number"
    pd.testing.assert_frame_equal(data, original)


def test_report_serializes_rule_contract_and_all_findings_have_required_fields():
    report = _qc(_frame(ph=4.0))
    payload = report.to_dict()
    assert payload["run_id"]
    assert payload["input_file_sha256"] == INPUT_SHA
    assert set(payload["rule_catalog"]) == {
        "sample_id_integrity", "required_ion_presence", "concentration_value",
        "unit_assessment", "ph_range", "tds_ion_sum", "tds_ec_ratio",
        "ec_cation_ratio", "cbe_status", "mad_outlier", "bdl_handling",
        "duplicate_resolution", "trace_completeness", "formula_pairing_integrity",
        "raw_corrected_difference",
    }
    for finding in payload["findings"]:
        assert {"rule_id", "rule_version", "severity", "observed_value", "threshold", "evidence", "message"} <= finding.keys()
        assert finding["basis"]
        assert finding["applicability_limitations"]
        assert finding["run_id"] == report.run_id
        assert finding["status"] in {"detected", "not_assessable", "confirmed", "dismissed", "unresolved"}
        assert isinstance(finding["trace_ids"], list)
        assert isinstance(finding["blocking"], bool)
        assert isinstance(finding["requires_confirmation"], bool)
        assert finding["expected_condition"]
    assert len(payload["known_limitations"]) >= 8
    for rule_id, definition in payload["rule_catalog"].items():
        assert definition["rule_id"] == rule_id
        assert definition["rule_version"]
        assert definition["severity"]
        assert "threshold" in definition
        assert definition["basis"]
        assert definition["applicability_limitations"]


def test_qc_on_workbook_derived_rows_preserves_source_file_sha256():
    fixture = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "sample_hydrochem.xlsx"
    before_sha = sha256_of_file(fixture)
    workbook = read_workbook(fixture)
    sheet = workbook.sheet("地下水")
    layout = detect_layout(sheet)
    sample_column = layout.sample_positions[0]["column"]
    data_rows = []
    sample_ids = []
    for row in range(layout.data_start_row, layout.data_end_row + 1):
        sample_cell = sheet.cell(row, sample_column)
        if sample_cell is None or not sample_cell.raw_text.strip():
            continue
        sample_id = sample_cell.raw_text.strip()
        sample_ids.append(sample_id)
        values = {}
        for ion, position in layout.ion_positions.items():
            cell = sheet.cell(row, position["column"])
            values[ion] = cell.cached_value if cell is not None and cell.is_formula else (None if cell is None else cell.value)
        data_rows.append(values)
    data = pd.DataFrame(data_rows, index=sample_ids)
    units = {ion: "mg/L" for ion in layout.ion_positions}
    report = run_quality_checks(
        data,
        input_file_sha256=workbook.sha256,
        units_map=units,
        water_types={sample_id: "groundwater" for sample_id in sample_ids},
    )
    after_sha = sha256_of_file(fixture)
    assert report.input_file_sha256 == before_sha == after_sha
    assert data.loc["D001", "HCO3"] == "<检出限"
