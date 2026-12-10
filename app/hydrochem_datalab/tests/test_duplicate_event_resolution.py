from __future__ import annotations

import io_excel
import pandas as pd
import pytest

from _excel_fixtures import write_xlsx
from core.cleaning import clean_records, detect_bdl
from core.consistency import UnconfirmedIssueError, verify_meq_consistency
from core.duplicate_utils import (
    DuplicateEventResolution,
    duplicate_event_id,
    resolve_duplicate_events,
)
from core.units import convert_dataframe
from detection_report import DetectionReport
from trace import DuplicateResolution, build_traces


def _rows(na_first=100, na_second=120):
    return [["样品编号", "Na (mg/L)"], ["D01", na_first], ["D01", na_second]]


def _table(book, sheet_name, report):
    sheet = next(sheet for sheet in book.sheets if sheet.name == sheet_name)
    return build_traces(
        sheet,
        file_sha256=book.sha256,
        ion_columns={2: "Na"},
        header_texts={2: "Na (mg/L)"},
        mapping_methods={2: "exact"},
        sample_ids={2: "D01", 3: "D01"},
        unit_by_column={2: "mg/L"},
        detection_report=report,
    )


def _resolution(table, *, select="last", confirmed_by="审核人"):
    duplicate = table.duplicates[0]
    matches = table.query_all(duplicate.sample_id, duplicate.ion)
    chosen = matches[-1] if select == "last" else matches[0]
    return DuplicateEventResolution(
        event_id=duplicate_event_id(
            duplicate.sheet,
            duplicate.sample_id,
            duplicate.ion,
            duplicate.conflicting_trace_ids,
            file_sha256=table.file_sha256,
        ),
        sample_id=duplicate.sample_id,
        ion=duplicate.ion,
        selected_trace_id=chosen.trace_id,
        confirmed_by=confirmed_by,
        note=f"选择 {chosen.cell_address}",
    )


def test_duplicate_events_are_resolved_per_sheet_in_reverse_order(tmp_path):
    path = write_xlsx(
        tmp_path / "two_sheets.xlsx",
        _rows(),
        extra_sheets={"Sheet2": _rows(200, 220)},
    )
    book = io_excel.read_workbook(path)
    report = DetectionReport()
    sheet1 = _table(book, "Sheet1", report)
    sheet2 = _table(book, "Sheet2", report)
    resolution1 = _resolution(sheet1, confirmed_by="用户一")
    resolution2 = _resolution(sheet2, confirmed_by="用户二")

    assert resolution1.event_id != resolution2.event_id
    assert len(report.items) == 2
    resolved = resolve_duplicate_events(
        {"Sheet1": sheet1, "Sheet2": sheet2},
        [resolution2, resolution1],
        report,
    )

    assert resolved["Sheet1"].query("D01", "Na").cell_address == "B3"
    assert resolved["Sheet2"].query("D01", "Na").cell_address == "B3"
    assert [item.raw_text for item in resolved["Sheet1"].query_all("D01", "Na")] == ["100", "120"]
    assert resolved["Sheet1"].resolutions[0].confirmed_by == "用户一"
    assert resolved["Sheet2"].resolutions[0].confirmed_by == "用户二"
    assert resolved["Sheet1"].resolutions[0].confirmed_at
    assert all(item.resolved for item in report.items)
    assert {item.sheet for item in report.items} == {"Sheet1", "Sheet2"}


def test_confirming_one_sheet_leaves_other_event_blocked(tmp_path):
    path = write_xlsx(
        tmp_path / "partial.xlsx",
        _rows(),
        extra_sheets={"Sheet2": _rows(200, 220)},
    )
    book = io_excel.read_workbook(path)
    report = DetectionReport()
    sheet1 = _table(book, "Sheet1", report)
    sheet2 = _table(book, "Sheet2", report)
    resolved = resolve_duplicate_events(
        {"Sheet1": sheet1, "Sheet2": sheet2},
        [_resolution(sheet1)],
        report,
    )

    assert resolved["Sheet1"].is_ready_for_computation
    assert not resolved["Sheet2"].is_ready_for_computation
    assert [item.sheet for item in report.unresolved_items] == ["Sheet2"]


def test_duplicate_events_from_different_files_keep_source_identity(tmp_path):
    path1 = write_xlsx(tmp_path / "first.xlsx", _rows(100, 120))
    path2 = write_xlsx(tmp_path / "second.xlsx", _rows(300, 320))
    book1 = io_excel.read_workbook(path1)
    book2 = io_excel.read_workbook(path2)
    report = DetectionReport()
    first = _table(book1, "Sheet1", report)
    second = _table(book2, "Sheet1", report)
    first_resolution = _resolution(first, confirmed_by="第一文件审核人")
    second_resolution = _resolution(second, confirmed_by="第二文件审核人")

    assert first.file_sha256 != second.file_sha256
    assert first_resolution.event_id != second_resolution.event_id
    assert len(report.items) == 2
    resolved = resolve_duplicate_events(
        {"first.xlsx": first, "second.xlsx": second},
        [second_resolution],
        report,
    )

    assert not resolved["first.xlsx"].is_ready_for_computation
    assert resolved["second.xlsx"].is_ready_for_computation
    assert {item.event_id for item in report.unresolved_items} == {first_resolution.event_id}


def test_legacy_resolution_refuses_ambiguous_source_match(tmp_path):
    path = write_xlsx(
        tmp_path / "ambiguous.xlsx",
        _rows(),
        extra_sheets={"Sheet2": _rows(200, 220)},
    )
    book = io_excel.read_workbook(path)
    first = _table(book, "Sheet1", DetectionReport())
    second = _table(book, "Sheet2", DetectionReport())
    chosen = first.query_all("D01", "Na")[-1]
    legacy = DuplicateResolution("D01", "Na", chosen.trace_id, "审核人")

    with pytest.raises(ValueError, match="无法唯一定位事件"):
        resolve_duplicate_events({"Sheet1": first, "Sheet2": second}, [legacy])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("≤0.05", 0.05), ("<=0.05", 0.05), ("<.05", 0.05), ("<=.05", 0.05)],
)
def test_bdl_additional_limit_forms_preserve_raw_text(raw, expected):
    detection = detect_bdl(raw)
    assert detection.is_bdl
    assert detection.detection_limit == pytest.approx(expected)
    assert detection.raw_text == raw


def test_bdl_additional_forms_are_cleaned_without_changing_replacement(tmp_path):
    raw_values = ["≤0.05", "<=0.05", "<.05", "<=.05"]
    path = write_xlsx(
        tmp_path / "bdl_forms.xlsx",
        [["样品编号", "Na (mg/L)"]]
        + [[f"D{i:02}", raw] for i, raw in enumerate(raw_values, start=1)],
    )
    book = io_excel.read_workbook(path)
    traces = build_traces(
        book.sheets[0],
        file_sha256=book.sha256,
        ion_columns={2: "Na"},
        header_texts={2: "Na (mg/L)"},
        mapping_methods={2: "exact"},
        sample_ids={row: f"D{row - 1:02}" for row in range(2, 6)},
        unit_by_column={2: "mg/L"},
    )
    result = clean_records(traces, bdl_method=1)

    for index, raw in enumerate(raw_values, start=1):
        record = result.query(f"D{index:02}", "Na")
        assert record.raw_text == raw
        assert record.is_bdl_replacement
        assert record.analysis_value == pytest.approx(0.025)


def test_header_status_without_raw_unit_becomes_blocking(tmp_path):
    path = write_xlsx(tmp_path / "no_unit_header.xlsx", [["样品编号", "Na", "Ca"], ["D01", 100, 60]])
    book = io_excel.read_workbook(path)
    traces = build_traces(
        book.sheets[0],
        file_sha256=book.sha256,
        ion_columns={2: "Na", 3: "Ca"},
        header_texts={2: "Na", 3: "Ca"},
        mapping_methods={2: "exact", 3: "exact"},
        sample_ids={2: "D01"},
        unit_by_column={2: None, 3: None},
    )
    report = DetectionReport()
    cleaned = clean_records(
        traces,
        unit_status={"Na": "header", "Ca": "header"},
        detection_report=report,
    )

    assert cleaned.query("D01", "Na").unit_status == "missing"
    assert cleaned.query("D01", "Na").effective_unit is None
    assert cleaned.query("D01", "Na").requires_confirmation
    assert report.requires_manual_confirmation

    source = pd.DataFrame({"Na": [100.0], "Ca": [60.0]}, index=["D01"])
    units = {"Na": "mg/L", "Ca": "mg/L"}
    meq = convert_dataframe(source, units, "meq/L")
    with pytest.raises(UnconfirmedIssueError):
        verify_meq_consistency(source, units, meq, trace_table=traces, detection_report=report)


def test_cleaning_issue_keeps_single_trace_as_conflicting_source():
    from core.cleaning import CleaningIssue

    issue = CleaningIssue(issue_type="NON_NUMERIC_VALUE", message="invalid", trace_id="trace-1")
    assert issue.conflicting_trace_ids == ("trace-1",)
