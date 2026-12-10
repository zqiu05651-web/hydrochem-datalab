from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from core.cleaning import BDL_METHOD_ZERO, clean_records
from core.quality_control import QualityFinding, QualityReport, run_quality_checks
from core.quality_control_rules import MAD_ROBUST_Z_COEFFICIENT, RULE_DEFINITIONS
from core.units import convert_dataframe
from detection_report import DetectionReport
from formula_pairing import DifferenceRow, PairingReport, pair_workbook_sheets
from io_excel import read_workbook
from layout_detect import detect_layout
from trace import DuplicateResolution, DuplicateSampleError, TraceTable, build_traces
from _trace_fixtures import covering_trace_table


IONS = ("Na", "K", "Ca", "Mg", "HCO3", "Cl", "SO4", "NO3", "F")
UNITS = {ion: "mg/L" for ion in IONS}
INPUT_SHA = hashlib.sha256(b"stage3a-b-rules").hexdigest()
SAMPLE = {"Na": 100.0, "K": 5.0, "Ca": 60.0, "Mg": 20.0, "HCO3": 300.0, "Cl": 90.0, "SO4": 80.0, "NO3": 10.0, "F": 1.0}


def _source(**changes):
    values = {**SAMPLE, **changes}
    return pd.DataFrame([values], index=["S01"])


def _run(data, *, trace_table=None, cleaning_result=None, detection_report=None, pairing_report=None, source_sha=INPUT_SHA, units=UNITS, report_cleaning_record_details=False):
    return run_quality_checks(
        data,
        input_file_sha256=source_sha,
        units_map=units,
        water_types={str(sample): "groundwater" for sample in data.index},
        trace_table=trace_table,
        cleaning_result=cleaning_result,
        detection_report=detection_report,
        pairing_report=pairing_report,
        report_cleaning_record_details=report_cleaning_record_details,
    )


def _traces(data, *, duplicate_na=False):
    meq = convert_dataframe(data.loc[:, list(IONS)], UNITS, "meq/L")
    table = covering_trace_table(
        meq,
        file_sha256=INPUT_SHA,
        duplicate={("S01", "Na")} if duplicate_na else set(),
    )
    return meq, table


def _finding(report, rule, *, sample="S01", finding_type=None):
    return next(
        item for item in report.findings
        if item.rule_id == rule
        and item.sample_id == sample
        and (finding_type is None or item.finding_type == finding_type)
    )


def test_missing_b_rule_inputs_are_explicitly_not_assessable():
    report = _run(_source())
    expected = {
        "bdl_handling": "cleaning_result_unavailable",
        "duplicate_resolution": "duplicate_inputs_unavailable",
        "trace_completeness": "trace_table_unavailable",
        "formula_pairing_integrity": "pairing_report_unavailable",
        "raw_corrected_difference": "pairing_report_unavailable",
    }
    for rule, issue_type in expected.items():
        assert any(item.rule_id == rule and item.severity == "not_assessable" and item.finding_type == issue_type for item in report.findings)


def test_no_bdl_or_duplicate_and_empty_pairing_report_are_assessable():
    data = _source()
    _, table = _traces(data)
    cleaning = clean_records(table)
    detection = DetectionReport()
    pairing = PairingReport((), (), (), ())
    report = _run(data, trace_table=table, cleaning_result=cleaning, detection_report=detection, pairing_report=pairing)
    assert not any(item.rule_id == "bdl_handling" for item in report.findings)
    assert not any(item.rule_id == "duplicate_resolution" for item in report.findings)
    assert not any(item.rule_id == "formula_pairing_integrity" for item in report.findings)
    assert any(item.rule_id == "raw_corrected_difference" and item.severity == "not_assessable" for item in report.findings)


def test_bdl_unknown_limit_uses_real_cleaning_result_and_preserves_all_inputs():
    source = _source()
    meq, table = _traces(source)
    source["HCO3"] = source["HCO3"].astype(object)
    source.loc["S01", "HCO3"] = "<检出限"
    records = tuple(
        replace(record, raw_text="<检出限", parsed_value=None, parse_status="non_numeric")
        if record.ion == "HCO3" else record
        for record in table.records
    )
    table = replace(table, records=records)
    detection = DetectionReport()
    cleaning = clean_records(table, bdl_method=BDL_METHOD_ZERO, detection_report=detection)
    bdl = cleaning.query("S01", "HCO3")
    assert bdl.is_bdl and bdl.analysis_value is None and bdl.bdl_replacement_value is None
    source_before = source.copy(deep=True)
    traces_before = table.to_dataframe().copy(deep=True)
    cleaning_before = cleaning.to_dataframe().copy(deep=True)
    detection_before = detection.to_dict()

    report = _run(source, trace_table=table, cleaning_result=cleaning, detection_report=detection)
    finding = _finding(report, "bdl_handling", finding_type="bdl_requires_confirmation")
    assert finding.severity == "error"
    assert finding.status == "unresolved"
    assert finding.blocking is True
    assert finding.requires_confirmation is True
    assert finding.observed_value == "<检出限"
    assert finding.evidence["unknown_limit"] is True
    assert finding.evidence["detection_limit"] is None
    assert finding.evidence["analysis_value"] is None
    assert finding.trace_ids == (bdl.trace_id,)
    pd.testing.assert_frame_equal(source, source_before)
    pd.testing.assert_frame_equal(table.to_dataframe(), traces_before)
    pd.testing.assert_frame_equal(cleaning.to_dataframe(), cleaning_before)
    assert detection.to_dict() == detection_before

    resolved_detection = DetectionReport(items=list(detection.items))
    event = resolved_detection.items[0]
    resolved_detection.mark_resolved(
        sheet=event.sheet,
        sample_id=event.sample_id,
        ion=event.ion,
        error_type=event.error_type,
        confirmed_by="reviewer",
        event_id=event.event_id,
    )
    resolved = _finding(
        _run(source, trace_table=table, cleaning_result=cleaning, detection_report=resolved_detection),
        "bdl_handling",
        finding_type="bdl_confirmed_in_detection_report",
    )
    assert resolved.status == "confirmed"
    assert resolved.blocking is False
    assert resolved.requires_confirmation is False


def test_handled_numeric_bdl_is_reported_without_inventing_confirmation():
    source = _source(HCO3="<0.05")
    numeric_source = _source()
    _, table = _traces(numeric_source)
    records = tuple(
        replace(record, raw_text="<0.05", parsed_value=None, parse_status="non_numeric")
        if record.ion == "HCO3" else record
        for record in table.records
    )
    table = replace(table, records=records)
    cleaning = clean_records(table, bdl_method=BDL_METHOD_ZERO)
    finding = _finding(_run(source, trace_table=table, cleaning_result=cleaning), "bdl_handling")
    assert finding.status == "detected"
    assert finding.blocking is False
    assert finding.requires_confirmation is False
    assert finding.evidence["raw_text"] == "<0.05"
    assert finding.evidence["bdl_replacement_value"] == pytest.approx(0.0)


def test_duplicate_status_comes_from_real_trace_and_detection_reports():
    data = _source()
    _, base_table = _traces(data, duplicate_na=True)
    na_records = tuple(item for item in base_table.records if item.sample_id == "S01" and item.ion == "Na")
    duplicate = DuplicateSampleError(
        sheet="Sheet1", sample_id="S01", ion="Na",
        conflicting_cells=[item.cell_address for item in na_records],
        conflicting_trace_ids=[item.trace_id for item in na_records],
    )
    table = replace(base_table, duplicates=(duplicate,))
    detection = DetectionReport()
    detection.add(duplicate)
    before = detection.to_dict()
    unresolved = _finding(_run(data, trace_table=table, detection_report=detection), "duplicate_resolution")
    assert unresolved.status == "unresolved"
    assert unresolved.severity == "error"
    assert unresolved.blocking and unresolved.requires_confirmation
    assert set(unresolved.trace_ids) == {item.trace_id for item in na_records}
    assert detection.to_dict() == before

    resolution = DuplicateResolution("S01", "Na", na_records[0].trace_id, "reviewer")
    resolved_table = replace(table, resolutions=(resolution,))
    event = detection.items[0]
    detection.mark_resolved(
        sheet=event.sheet, sample_id=event.sample_id, ion=event.ion,
        error_type=event.error_type, confirmed_by="reviewer", event_id=event.event_id,
    )
    resolved = _finding(_run(data, trace_table=resolved_table, detection_report=detection), "duplicate_resolution")
    assert resolved.status == "confirmed"
    assert resolved.blocking is False
    assert resolved.requires_confirmation is False


def test_detection_duplicate_without_trace_group_stays_unresolved_and_qc_blocking():
    data = _source()
    _, table = _traces(data)
    event = DuplicateSampleError(
        sheet="Sheet1", sample_id="S01", ion="Na",
        conflicting_cells=["B2", "B3"], conflicting_trace_ids=["aaaaaaaaaaaa:Sheet1!B2", "aaaaaaaaaaaa:Sheet1!B3"],
    )
    detection = DetectionReport()
    detection.add(event)
    finding = _finding(
        _run(data, trace_table=table, detection_report=detection),
        "duplicate_resolution", finding_type="duplicate_trace_group_missing",
    )
    assert finding.status == "unresolved"
    assert finding.severity == "error"
    assert finding.blocking and finding.requires_confirmation
    assert set(finding.trace_ids) == set(event.conflicting_trace_ids)


def test_trace_completeness_links_original_excel_cell_and_reports_missing_trace():
    data = _source()
    _, table = _traces(data)
    cleaning = clean_records(table)
    na = next(item for item in table.records if item.sample_id == "S01" and item.ion == "Na")
    complete = _run(data, trace_table=table, cleaning_result=cleaning)
    assert not any(item.rule_id == "trace_completeness" and item.field == "Na" for item in complete.findings)
    assert na.trace_id == f"{INPUT_SHA[:12]}:Sheet1!{na.cell_address}"
    assert na.excel_row > 0 and na.excel_column > 0

    missing_table = replace(table, records=tuple(item for item in table.records if item.trace_id != na.trace_id))
    missing = _finding(_run(data, trace_table=missing_table), "trace_completeness", finding_type="trace_record_missing")
    assert missing.field == "Na"
    assert missing.severity == "error"
    assert missing.blocking and missing.requires_confirmation
    assert missing.trace_ids == ()
    assert missing.evidence["reason"] == "no matching CellTrace"
    assert "row_position" not in missing.evidence


def test_trace_completeness_only_checks_fields_in_celltrace_ion_scope():
    data = _source(pH=7.2, TDS=650.0, EC=900.0)
    _, table = _traces(data)
    cleaning = clean_records(table)

    report = _run(data, trace_table=table, cleaning_result=cleaning)
    missing = [
        item for item in report.findings
        if item.rule_id == "trace_completeness" and item.finding_type == "trace_record_missing"
    ]
    assert missing == []
    assert not any(
        item.rule_id == "trace_completeness" and item.field in {"pH", "TDS", "EC"}
        for item in report.findings
    )

    without_na = replace(
        table,
        records=tuple(item for item in table.records if not (item.sample_id == "S01" and item.ion == "Na")),
    )
    ion_missing = _finding(
        _run(data, trace_table=without_na, cleaning_result=clean_records(without_na)),
        "trace_completeness",
        finding_type="trace_record_missing",
    )
    assert ion_missing.field == "Na"
    assert ion_missing.blocking and ion_missing.requires_confirmation


def test_missing_cleaning_result_is_summarized_unless_field_details_are_requested():
    data = _source()
    _, table = _traces(data)

    summary_report = _run(data, trace_table=table)
    summaries = [
        item for item in summary_report.findings
        if item.rule_id == "trace_completeness" and item.finding_type == "cleaning_records_unavailable"
    ]
    assert len(summaries) == 1
    assert summaries[0].severity == "not_assessable"
    assert summaries[0].status == "not_assessable"
    assert summaries[0].evidence["missing_cleaning_record_count"] == len(IONS)
    assert not any(item.finding_type == "cleaning_record_missing" for item in summary_report.findings)

    empty_trace_report = _run(data, trace_table=replace(table, records=()))
    empty_trace_summary = [
        item for item in empty_trace_report.findings
        if item.rule_id == "trace_completeness" and item.finding_type == "cleaning_records_unavailable"
    ]
    assert len(empty_trace_summary) == 1
    assert empty_trace_summary[0].evidence["missing_cleaning_record_count"] == 0
    assert empty_trace_summary[0].evidence["expected_trace_link_count"] == len(IONS)
    assert empty_trace_summary[0].evidence["available_trace_link_count"] == 0
    assert sum(
        item.finding_type == "trace_record_missing"
        for item in empty_trace_report.findings
        if item.rule_id == "trace_completeness"
    ) == len(IONS)

    detailed_report = _run(data, trace_table=table, report_cleaning_record_details=True)
    details = [
        item for item in detailed_report.findings
        if item.rule_id == "trace_completeness" and item.finding_type == "cleaning_record_missing"
    ]
    assert len(details) == len(IONS)
    assert {item.field for item in details} == set(IONS)
    assert not any(item.finding_type == "cleaning_records_unavailable" for item in detailed_report.findings)


def test_real_workbook_trace_scope_excludes_non_ion_measurements():
    fixture = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "sample_hydrochem.xlsx"
    workbook = read_workbook(fixture)
    sheet = workbook.sheet("地下水")
    layout = detect_layout(sheet)
    ion_columns = {
        position["column"]: ion
        for ion, position in layout.ion_positions.items()
        if ion in IONS and "column" in position
    }
    header_row = layout.header_rows[-1]
    header_texts = {column: str(sheet.cell(header_row, column).value or "") for column in ion_columns}
    mapping_methods = {
        column: layout.ion_positions[ion]["mapping_method"]
        for column, ion in ion_columns.items()
    }
    sample_column = layout.sample_positions[0]["column"]
    sample_ids = {
        row: sheet.cell(row, sample_column).raw_text.strip()
        for row in range(layout.data_start_row, layout.data_end_row + 1)
        if sheet.cell(row, sample_column) and sheet.cell(row, sample_column).raw_text.strip()
    }
    table = build_traces(
        sheet,
        file_sha256=workbook.sha256,
        ion_columns=ion_columns,
        header_texts=header_texts,
        mapping_methods=mapping_methods,
        sample_ids=sample_ids,
    )
    rows = []
    ids = []
    for row, sample_id in sample_ids.items():
        values = {}
        for column, ion in ion_columns.items():
            cell = sheet.cell(row, column)
            values[ion] = cell.cached_value if cell.is_formula else cell.value
        values.update({"pH": 7.2, "TDS": 650.0, "EC": 900.0})
        rows.append(values)
        ids.append(sample_id)
    data = pd.DataFrame(rows, index=ids)
    cleaning = clean_records(table)
    report = _run(
        data,
        trace_table=table,
        cleaning_result=cleaning,
        source_sha=workbook.sha256,
        units={**UNITS, "TDS": "mg/L", "EC": "uS/cm"},
    )

    assert table.records
    assert not any(
        item.rule_id == "trace_completeness"
        and item.finding_type == "trace_record_missing"
        and item.field in {"pH", "TDS", "EC"}
        for item in report.findings
    )
    assert not any(
        item.rule_id == "trace_completeness" and item.finding_type == "trace_record_missing"
        for item in report.findings
    )


def test_mad_robust_z_coefficient_is_centralized_and_unchanged():
    assert MAD_ROBUST_Z_COEFFICIENT == pytest.approx(0.6745)
    assert "0.6745" in RULE_DEFINITIONS["mad_outlier"]["basis"]
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 100.0]
    data = pd.DataFrame({"Na": values}, index=[f"S{i}" for i in range(len(values))])
    report = _run(data)
    outlier = next(
        item for item in report.findings
        if item.rule_id == "mad_outlier" and item.sample_id == "S7" and item.field == "Na"
    )
    assert outlier.severity == "info"
    assert outlier.observed_value == pytest.approx(MAD_ROBUST_Z_COEFFICIENT * (100 - 4.5) / 2.0)


def test_pairing_and_raw_corrected_differences_use_real_pairing_report(tmp_path):
    fixture = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "sample_hydrochem.xlsx"
    workbook = read_workbook(fixture)
    pairing = pair_workbook_sheets(workbook)
    before = pairing.to_dict()
    data = pd.DataFrame([SAMPLE], index=["D01"])
    report = _run(data, pairing_report=pairing, source_sha=workbook.sha256)
    assert any(item.rule_id == "formula_pairing_integrity" and item.finding_type == "formula_cached_value_missing" for item in report.findings)
    formula = next(item for item in report.findings if item.rule_id == "formula_pairing_integrity" and item.finding_type == "FORMULA_DERIVED" and item.sample_id == "D01" and item.field.startswith("Na@"))
    assert formula.status == "unresolved"
    assert formula.requires_confirmation and formula.blocking
    assert formula.trace_ids

    difference = next(item for item in report.findings if item.rule_id == "raw_corrected_difference" and item.sample_id == "D01" and item.field.startswith("Na@"))
    assert difference.status == "unresolved"
    assert difference.requires_confirmation
    assert difference.evidence["raw_value"] == pytest.approx(100.0)
    assert difference.evidence["corrected_value"] == pytest.approx(140.0)
    assert difference.evidence["difference"] == pytest.approx(40.0)
    assert difference.evidence["relative_change"] == pytest.approx(0.4)
    assert difference.evidence["raw_trace_id"] and difference.evidence["corrected_trace_id"]
    assert pairing.to_dict() == before

    issue = next(item for item in pairing.unresolved_issues if item.code == "FORMULA_DERIVED" and item.sample_id == "D01" and item.ion == "Na")
    pairing.confirm(issue.issue_id, confirmed_by="reviewer", rationale="核对原始单元格和公式", trace_ids=issue.trace_ids)
    confirmed = _run(data, pairing_report=pairing, source_sha=workbook.sha256)
    confirmed_difference = next(item for item in confirmed.findings if item.rule_id == "raw_corrected_difference" and item.sample_id == "D01" and item.field.startswith("Na@"))
    assert confirmed_difference.status == "confirmed"
    assert confirmed_difference.requires_confirmation is False


def test_finding_round_trip_keeps_new_fields_and_legacy_defaults():
    report = _run(_source())
    original = next(item for item in report.findings if item.rule_id == "ph_range" and item.severity == "not_assessable")
    restored = QualityFinding.from_dict(original.to_dict())
    assert restored == original
    legacy = {key: value for key, value in original.to_dict().items() if key not in {"run_id", "status", "trace_ids", "blocking", "requires_confirmation", "expected_condition"}}
    restored_legacy = QualityFinding.from_dict(legacy)
    assert restored_legacy.run_id == ""
    assert restored_legacy.status == "detected"
    assert restored_legacy.trace_ids == ()
    assert restored_legacy.blocking is False
    assert restored_legacy.requires_confirmation is False
    restored_report = QualityReport.from_dict(report.to_dict())
    assert restored_report.to_dict() == report.to_dict()


def test_equal_raw_corrected_pair_has_zero_difference_without_confirmation_requirement():
    row = DifferenceRow(
        water_type="groundwater", sample_id="S01", raw_sample_id="S01", corrected_sample_id="S01",
        ion="Na", raw_sheet="raw", raw_cell="B2", raw_trace_id="rawsha:raw!B2", raw_value=100.0,
        corrected_sheet="corrected", corrected_cell="B2", corrected_trace_id="corrsha:corrected!B2", corrected_value=100.0,
        ratio=1.0, formula_multiplier=None, formula_multiplier_matches=None,
        formula_source_matches_pair=None, status="numeric_pair",
    )
    pairing = PairingReport((), (), (row,), ())
    finding = _finding(_run(_source(), pairing_report=pairing), "raw_corrected_difference")
    assert finding.observed_value == pytest.approx(0.0)
    assert finding.evidence["relative_change"] == pytest.approx(0.0)
    assert finding.status == "detected"
    assert finding.blocking is False
    assert finding.requires_confirmation is False
    assert set(finding.trace_ids) == {row.raw_trace_id, row.corrected_trace_id}

