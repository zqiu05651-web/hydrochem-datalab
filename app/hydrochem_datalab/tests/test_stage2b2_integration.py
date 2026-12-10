from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from column_mapper import map_headers
from core.cleaning import BDL_METHOD_ZERO, BDL_METHOD_HALF, BDL_METHOD_LIMIT, clean_records, detect_bdl
from core.consistency import UnconfirmedIssueError, compute_cbe_verified
from core.constants import DEFAULT_ANIONS, DEFAULT_CATIONS, REQUIRED_IONS
from core.units import convert
from detection_report import ConfirmationItem, DetectionReport
from formula_pairing import identify_formulas, pair_workbook_sheets
from io_excel import read_workbook
from layout_detect import detect_layout
from scripts.make_sample_xlsx import make_sample_xlsx
from trace import TraceTable, build_traces


PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "sample_hydrochem.xlsx"


@pytest.fixture(scope="module")
def workbook_record(tmp_path_factory):
    path = FIXTURE
    if not path.is_file():
        path = make_sample_xlsx(tmp_path_factory.mktemp("hydrochem") / "sample_hydrochem.xlsx")
    return read_workbook(path)


def _sheet_pipeline(workbook, sheet_name):
    sheet = workbook.sheet(sheet_name)
    layout = detect_layout(sheet)
    assert layout.layout_type == "horizontal"
    header_row = layout.header_rows[-1]
    columns = list(range(1, sheet.max_column + 1))
    headers = [sheet.cell(header_row, col).value for col in columns]
    unit_values = [sheet.cell(layout.unit_row, col).value for col in columns] if layout.unit_row else None
    mapping = map_headers(headers, units=unit_values)
    ion_columns = {item["column"]: ion for ion, item in layout.ion_positions.items() if "column" in item}
    header_texts = {col: str(sheet.cell(header_row, col).value or "") for col in ion_columns}
    methods = {col: layout.ion_positions[ion]["mapping_method"] for col, ion in ion_columns.items()}
    units = {col: layout.units[ion]["text"] for col, ion in ion_columns.items()}
    sample_col = layout.sample_positions[0]["column"]
    sample_ids = {
        row: str(sheet.cell(row, sample_col).raw_text).strip()
        for row in range(layout.data_start_row, layout.data_end_row + 1)
        if sheet.cell(row, sample_col) and sheet.cell(row, sample_col).raw_text.strip()
    }
    traces = build_traces(
        sheet,
        file_sha256=workbook.sha256,
        ion_columns=ion_columns,
        header_texts=header_texts,
        mapping_methods=methods,
        sample_ids=sample_ids,
        unit_by_column=units,
    )
    cleaning = clean_records(traces, mapping_report=mapping)
    return sheet, layout, mapping, traces, cleaning


def _verified_sample(workbook, sheet_name, sample_id):
    sheet, layout, mapping, traces, cleaning = _sheet_pipeline(workbook, sheet_name)
    sample_col = layout.sample_positions[0]["column"]
    row_matches = [
        row for row in range(layout.data_start_row, layout.data_end_row + 1)
        if sheet.cell(row, sample_col).raw_text.strip() == sample_id
    ]
    assert len(row_matches) == 1
    row = row_matches[0]
    values = {}
    source_units = {}
    for ion, position in layout.ion_positions.items():
        if ion not in (*DEFAULT_CATIONS, *DEFAULT_ANIONS):
            continue
        cell = sheet.cell(row, position["column"])
        value = cell.cached_value if cell.is_formula else cell.value
        if value is None or not isinstance(value, (int, float)):
            continue
        values[ion] = float(value)
        source_units[ion] = layout.units[ion]["text"]
    source = pd.DataFrame([values], index=[sample_id])
    meq = pd.DataFrame(
        [{ion: convert(value, source_units[ion], "meq/L", ion=ion) for ion, value in values.items()}],
        index=[sample_id],
    )
    selected = tuple(item for item in traces.records if item.sample_id == sample_id)
    selected_traces = TraceTable(records=selected, file_sha256=workbook.sha256)
    return source, source_units, meq, selected_traces


def test_real_workbook_read_layout_mapping_cleaning_and_trace(workbook_record):
    assert workbook_record.sheet_names == ("地下水", "修正后地下水", "地表水", "修正后地表水")
    before = workbook_record.path.stat().st_mtime_ns
    for sheet_name in workbook_record.sheet_names:
        sheet, layout, mapping, traces, cleaning = _sheet_pipeline(workbook_record, sheet_name)
        assert layout.header_rows == (4,)
        assert layout.unit_row == 5
        assert layout.data_start_row == 6
        assert layout.data_end_row < sheet.max_row
        assert layout.summary_rows
        assert sheet.cell(1, 1).raw_text in ("原始地下水", "修正后地下水", "原始地表水", "修正后地表水")
        assert any(item.field == "Na_K" for item in mapping.items)
        assert any("实验室备注" in value for value in mapping.unknown_columns)
        assert traces.records
        assert traces.records[0].trace_id.endswith(":" + traces.records[0].sheet + "!" + traces.records[0].cell_address)
        assert cleaning
    assert workbook_record.path.stat().st_mtime_ns == before


def test_bdl_blank_text_and_cleaning_confirmation_are_preserved(workbook_record):
    sheet, _, _, _, cleaning = _sheet_pipeline(workbook_record, "地下水")
    assert detect_bdl("<0.05").detection_limit == pytest.approx(0.05)
    unknown = detect_bdl("＜检出限")
    assert unknown.is_bdl is True
    assert unknown.token_type == "unknown_limit"
    assert unknown.detection_limit is None
    assert unknown.limit_parsed is False
    assert detect_bdl("ND").is_bdl
    d02_hco3 = next(record for record in cleaning.records if record.raw_text == "<0.05")
    assert d02_hco3.is_bdl_replacement
    assert d02_hco3.raw_text == "<0.05"
    assert d02_hco3.analysis_value == 0.0
    nd = next(record for record in cleaning.records if record.raw_text == "ND")
    assert nd.is_bdl and nd.analysis_value == 0.0
    assert sheet.cell(11, 6).value is None
    assert any(record.raw_text == "ND" for record in cleaning.records)
    less_than_text = next(record for record in cleaning.records if record.raw_text == "<检出限")
    assert less_than_text.is_bdl
    assert less_than_text.value_type != "BDL_replacement"
    assert less_than_text.analysis_value is None
    assert less_than_text.bdl_replacement_value is None
    assert less_than_text.is_bdl_replacement is False
    assert less_than_text.issue_type == "UNPARSEABLE_BDL"
    assert less_than_text.requires_confirmation is True
    assert any(issue.issue_type == "UNPARSEABLE_BDL" and "检出限" in issue.message for issue in cleaning.issues)
    assert any(issue.issue_type == "K_NA_COMBINED" for issue in cleaning.issues)


@pytest.mark.parametrize("method", [BDL_METHOD_ZERO, BDL_METHOD_HALF, BDL_METHOD_LIMIT])
def test_unknown_limit_bdl_blocks_formal_cbe_even_after_unrelated_confirmation(workbook_record, method):
    sheet, _, _, raw_traces, _ = _sheet_pipeline(workbook_record, "地下水")
    cleaning = clean_records(raw_traces, bdl_method=method)
    unknown_record = cleaning.query("D001", "HCO3")
    assert unknown_record.analysis_value is None
    assert unknown_record.issue_type == "UNPARSEABLE_BDL"
    bdl_issue = next(
        issue for issue in cleaning.issues
        if issue.issue_type == "UNPARSEABLE_BDL" and issue.sample_id == "D001" and issue.ion == "HCO3"
    )
    report = DetectionReport()
    report.add(bdl_issue)

    source, units, meq, sample_traces = _verified_sample(workbook_record, "地下水", "D001")
    raw_source_before = source.copy(deep=True)
    source_trace = next(item for item in sample_traces.records if item.ion == "HCO3")
    assert source_trace.raw_text == "<检出限"
    assert sheet.cell(source_trace.excel_row, source_trace.excel_column).value == "<检出限"
    assert "HCO3" not in source.columns

    unrelated = report.add(ConfirmationItem(
        error_type="FORMULA_DERIVED", message="无关公式问题", sheet="Sheet1", sample_id="D01", ion="Na"
    ))
    assert report.mark_resolved(
        sheet=unrelated.sheet,
        sample_id=unrelated.sample_id,
        ion=unrelated.ion,
        error_type=unrelated.error_type,
        confirmed_by="reviewer",
        note="仅确认无关问题",
        event_id=unrelated.event_id,
    )
    assert report.requires_manual_confirmation is True
    with pytest.raises(UnconfirmedIssueError):
        compute_cbe_verified(source, units, meq, trace_table=sample_traces, detection_report=report)
    pd.testing.assert_frame_equal(source, raw_source_before)
    assert sheet.cell(source_trace.excel_row, source_trace.excel_column).value == "<检出限"


def test_formula_pairing_preserves_cache_sources_and_reports_unmatched_rows(workbook_record):
    flags = identify_formulas(workbook_record)
    by_cell = {(item.sheet, item.cell): item for item in flags}
    assert by_cell[("修正后地下水", "B6")].formula_text == "='地下水'!B6*1.4"
    assert by_cell[("修正后地下水", "B6")].cached_value == pytest.approx(140)
    assert by_cell[("修正后地下水", "F6")].cached_value is not None
    assert by_cell[("修正后地下水", "P6")].multiplier == pytest.approx(1.6 / 1.27)
    assert by_cell[("修正后地下水", "Q6")].status == "parsed"
    assert by_cell[("修正后地下水", "R6")].status == "parsed"
    assert by_cell[("修正后地下水", "S6")].status == "含公式，未解析"
    assert by_cell[("修正后地下水", "B11")].cached_value is None
    assert by_cell[("修正后地下水", "S6")].cached_value is None

    report = pair_workbook_sheets(workbook_record)
    codes = {issue.code for issue in report.issues}
    assert "DUPLICATE_SAMPLE_ID" in codes
    assert "SAMPLE_ID_NORMALIZATION_COLLISION" in codes
    assert "RAW_SAMPLE_MISSING" in codes
    assert "CORRECTED_SAMPLE_MISSING" in codes
    assert "FORMULA_RATIO_MISMATCH" in codes
    assert "FORMULA_CACHE_UNAVAILABLE" in codes
    na = next(item for item in report.differences if item.sample_id == "D01" and item.ion == "Na")
    assert na.raw_sample_id == "D01" and na.corrected_sample_id == "D01"
    assert (na.raw_sheet, na.corrected_sheet) == ("地下水", "修正后地下水")
    assert na.raw_cell == "B6" and na.corrected_cell == "B6"
    assert na.ratio == pytest.approx(1.4)
    assert na.formula_multiplier == pytest.approx(1.4)
    assert na.formula_multiplier_matches is True
    assert na.formula_consistent is True
    assert na.formula_source_matches_pair is True
    assert na.match_status == na.status
    d001_na = next(item for item in report.differences if item.sample_id == "D001" and item.ion == "Na")
    assert d001_na.ratio == pytest.approx(1.4)
    assert d001_na.formula_multiplier == pytest.approx(1.5)
    assert d001_na.formula_consistent is False
    d04_na = next(item for item in report.differences if item.sample_id == "D04" and item.ion == "Na")
    assert d04_na.ratio is None
    d08_na = next(item for item in report.differences if item.sample_id == "D08" and item.ion == "Na")
    assert d08_na.raw_value == 0 and d08_na.ratio is None
    assert any(item.ion == "CO3" and item.ratio is None for item in report.differences)
    raw_clean = _sheet_pipeline(workbook_record, "地下水")[4]
    corrected_clean = _sheet_pipeline(workbook_record, "修正后地下水")[4]
    raw_na = raw_clean.query("D01", "Na")
    corrected_na = corrected_clean.query("D01", "Na")
    assert raw_na.raw_text == "100" and raw_na.value_type == "measured"
    assert corrected_na.raw_text == "='地下水'!B6*1.4"
    assert corrected_na.analysis_value == pytest.approx(140)
    assert corrected_na.value_type == "formula_derived"


@pytest.mark.parametrize(
    ("raw_sheet", "corrected_sheet"),
    [("地下水", "修正后地下水"), ("地表水", "修正后地表水")],
)
def test_raw_and_corrected_cbe_are_separate_and_confirmation_gated(workbook_record, raw_sheet, corrected_sheet):
    raw_source, raw_units, raw_meq, raw_traces = _verified_sample(workbook_record, raw_sheet, "D01")
    raw_result = compute_cbe_verified(
        raw_source, raw_units, raw_meq,
        trace_table=raw_traces,
        detection_report=DetectionReport(),
    )
    assert raw_result.cbe.loc["D01", "status"] in ("合格", "警告", "不合格")

    corrected_source, corrected_units, corrected_meq, corrected_traces = _verified_sample(workbook_record, corrected_sheet, "D01")
    pairing = pair_workbook_sheets(workbook_record)
    detections = DetectionReport()
    pairing.register_unresolved(detections)
    with pytest.raises(UnconfirmedIssueError):
        compute_cbe_verified(
            corrected_source, corrected_units, corrected_meq,
            trace_table=corrected_traces,
            detection_report=detections,
        )
    assert raw_source.loc["D01", "Na"] == 100
    assert corrected_source.loc["D01", "Na"] == 140

    formula_issue = next(item for item in pairing.unresolved_issues if item.code == "FORMULA_DERIVED")
    pairing.confirm(formula_issue.issue_id, confirmed_by="reviewer", rationale="核对修正记录与原始单元格")
    assert not pairing.is_ready_for_computation
    assert detections.unresolved_items

    for issue in pairing.unresolved_issues:
        pairing.confirm(issue.issue_id, confirmed_by="reviewer", rationale="逐项核对本模拟样例")
    for item in tuple(detections.unresolved_items):
        assert detections.mark_resolved(
            sheet=item.sheet,
            sample_id=item.sample_id,
            ion=item.ion,
            error_type=item.error_type,
            confirmed_by="reviewer",
            note="逐项人工确认模拟样例",
            event_id=item.event_id,
        )
    assert not detections.unresolved_items
    corrected_result = compute_cbe_verified(
        corrected_source, corrected_units, corrected_meq,
        trace_table=corrected_traces,
        detection_report=detections,
    )
    assert corrected_result.cbe.index.tolist() == ["D01"]
    assert raw_source.loc["D01", "Na"] == 100
    assert corrected_source.loc["D01", "Na"] == 140


def test_generator_is_repeatable(tmp_path):
    first = make_sample_xlsx(tmp_path / "one.xlsx")
    second = make_sample_xlsx(tmp_path / "two.xlsx")
    assert first.read_bytes() == second.read_bytes()
    first_record, second_record = read_workbook(first), read_workbook(second)
    assert first_record.sheet_names == second_record.sheet_names
    assert first_record.sheet("地下水").cell(6, 2).value == second_record.sheet("地下水").cell(6, 2).value

