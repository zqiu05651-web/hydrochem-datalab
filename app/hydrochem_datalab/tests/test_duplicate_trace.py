"""重复样品编号：检测、query 拒绝、人工确认闭环、trace 解释整合。"""

from __future__ import annotations

import pandas as pd
import pytest

import core.consistency as consistency_module
import io_excel
from _excel_fixtures import write_xlsx
from _trace_fixtures import covering_trace_table
from core.consistency import (
    TraceCoverageError,
    UnconfirmedIssueError,
    VerifiedCBEResult,
    compute_cbe_verified,
    verify_meq_consistency,
)
from core.duplicate_utils import resolve_duplicate_events
from core.units import convert_dataframe
from detection_report import ConfirmationItem, DetectionReport
from trace import (
    DuplicateResolution,
    DuplicateSampleError,
    TraceTable,
    build_traces,
)

ION_ORDER = ("Na", "K", "Ca", "Mg", "HCO3", "Cl", "SO4", "NO3", "F")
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


def _book_with_duplicate_samples(tmp_path, *, rows_override=None):
    header = ["样品编号", *ION_ORDER]
    d01_first = ["D01", 100, 5, 60, 20, 300, 90, 80, 10, 1]
    d01_second = ["D01", 120, 6, 55, 22, 310, 88, 78, 10, 1]
    d02 = ["D02", 110, 5.5, 58, 21, 305, 89, 79, 10, 1]
    rows = rows_override or [header, d01_first, d01_second, d02]
    path = write_xlsx(tmp_path / "duplicates.xlsx", rows)
    return io_excel.read_workbook(path)


def _duplicate_table(book, report=None):
    ion_columns = {index + 2: ion for index, ion in enumerate(ION_ORDER)}
    return build_traces(
        book.sheets[0],
        file_sha256=book.sha256,
        ion_columns=ion_columns,
        header_texts={column: ion for column, ion in ion_columns.items()},
        mapping_methods={column: "exact" for column in ion_columns},
        sample_ids={2: "D01", 3: "D01", 4: "D02"},
        unit_by_column={column: "mg/L" for column in ion_columns},
        detection_report=report,
    )


def _cbe_inputs():
    source = pd.DataFrame([dict(GOLDEN)], index=["D01"])
    units = {ion: "mg/L" for ion in GOLDEN}
    meq = convert_dataframe(source, units, "meq/L")
    return source, units, meq


def _clean_context(meq):
    return {"trace_table": covering_trace_table(meq), "detection_report": DetectionReport()}


def _all_resolutions(table, *, select="first", exclude=None):
    exclude = exclude or set()
    resolutions = []
    for duplicate in table.duplicates:
        if duplicate.ion in exclude:
            selected = None
        else:
            matches = table.query_all(duplicate.sample_id, duplicate.ion)
            selected = (matches[0] if select == "first" else matches[-1]).trace_id
        resolutions.append(
            DuplicateResolution(
                sample_id=duplicate.sample_id,
                ion=duplicate.ion,
                selected_trace_id=selected,
                confirmed_by="测试用户",
                note="以第一条记录为准（示例）",
            )
        )
    return resolutions


# =====================================================================
# 检测与结构化记录
# =====================================================================
def test_duplicate_detection_creates_structured_items(tmp_path):
    book = _book_with_duplicate_samples(tmp_path)
    report = DetectionReport()
    table = _duplicate_table(book, report)

    assert len(table.duplicates) == len(ION_ORDER)
    assert len(report.items) == len(ION_ORDER)
    item = report.items[0]
    assert item.error_type == "DUPLICATE_SAMPLE_ION"
    assert item.severity == "error"
    assert item.requires_manual_confirmation is True
    assert item.sheet == "Sheet1"
    assert item.sample_id == "D01"
    assert item.ion in ION_ORDER
    assert len(item.conflicting_cells) == 2
    assert report.requires_manual_confirmation is True


def test_query_raises_and_message_lists_all_cells(tmp_path):
    book = _book_with_duplicate_samples(tmp_path)
    table = _duplicate_table(book)

    with pytest.raises(DuplicateSampleError) as excinfo:
        table.query("D01", "Na")
    error = excinfo.value
    assert error.error_type == "DUPLICATE_SAMPLE_ION"
    assert error.requires_manual_confirmation is True
    assert error.sheet == "Sheet1"
    assert error.sample_id == "D01"
    assert error.ion == "Na"
    assert "B2" in error.message and "B3" in error.message
    assert set(error.conflicting_cells) == {"B2", "B3"}


def test_query_all_returns_every_record_with_positions(tmp_path):
    book = _book_with_duplicate_samples(tmp_path)
    table = _duplicate_table(book)
    records = table.query_all("D01", "Na")

    assert len(records) == 2
    assert {record.cell_address for record in records} == {"B2", "B3"}
    assert {record.raw_text for record in records} == {"100", "120"}
    assert len({record.trace_id for record in records}) == 2
    assert table.query_all("D02", "Na")[0].cell_address == "B4"


def test_unique_lookup_still_works(tmp_path):
    book = _book_with_duplicate_samples(tmp_path)
    table = _duplicate_table(book)
    assert table.query("D02", "Ca").cell_address == "D4"
    assert table.query("D99", "Ca") is None


# =====================================================================
# 未确认前：验证与 CBE 入口必须拒绝
# =====================================================================
def test_verification_refuses_before_confirmation(tmp_path):
    book = _book_with_duplicate_samples(tmp_path)
    report = DetectionReport()
    table = _duplicate_table(book, report)
    source, units, meq = _cbe_inputs()

    with pytest.raises((TraceCoverageError, UnconfirmedIssueError)) as excinfo:
        verify_meq_consistency(
            source, units, meq, trace_table=table, detection_report=report
        )
    assert "D01" in str(excinfo.value)

    with pytest.raises(UnconfirmedIssueError):
        verify_meq_consistency(
            source,
            units,
            meq,
            trace_table=covering_trace_table(meq),
            detection_report=report,
        )


def test_compute_cbe_verified_refuses_and_does_not_call_cbe(tmp_path, monkeypatch):
    book = _book_with_duplicate_samples(tmp_path)
    report = DetectionReport()
    table = _duplicate_table(book, report)
    source, units, meq = _cbe_inputs()

    called = []
    monkeypatch.setattr(
        consistency_module,
        "compute_cbe",
        lambda *args, **kwargs: called.append(1) or (_ for _ in ()).throw(
            AssertionError("未确认前不得调用 compute_cbe")
        ),
    )
    with pytest.raises((TraceCoverageError, UnconfirmedIssueError)):
        compute_cbe_verified(
            source, units, meq, trace_table=table, detection_report=report
        )
    assert called == []


# =====================================================================
# 人工确认闭环（同时清 ION 与 ID 两类记录）
# =====================================================================
def test_resolution_closes_both_problem_types(tmp_path):
    book = _book_with_duplicate_samples(tmp_path)
    report = DetectionReport()
    table = _duplicate_table(book, report)

    # 模拟清洗阶段登记的 DUPLICATE_SAMPLE_ID（同一事件、另一种记录）
    for duplicate in table.duplicates:
        report.add(
            ConfirmationItem(
                error_type="DUPLICATE_SAMPLE_ID",
                message=duplicate.message,
                sheet=duplicate.sheet,
                sample_id=duplicate.sample_id,
                ion=duplicate.ion,
                conflicting_cells=tuple(duplicate.conflicting_cells),
                conflicting_trace_ids=tuple(duplicate.conflicting_trace_ids),
            )
        )
    assert len(report.unresolved_items) == 2 * len(ION_ORDER)

    resolved = resolve_duplicate_events(table, _all_resolutions(table), report)

    assert resolved.is_ready_for_computation is True
    assert report.unresolved_items == ()
    assert report.requires_manual_confirmation is False
    assert resolved.query("D01", "Na").cell_address == "B2"
    assert len(resolved.query_all("D01", "Na")) == 2  # 原始记录不被删

    source, units, meq = _cbe_inputs()
    result = compute_cbe_verified(
        source, units, meq, trace_table=resolved, detection_report=report
    )
    assert float(result.cbe.loc["D01", "cbe_pct"]) == pytest.approx(-1.1786, abs=1e-4)


def test_resolution_is_isolated_per_event(tmp_path):
    book = _book_with_duplicate_samples(tmp_path)
    report = DetectionReport()
    table = _duplicate_table(book, report)

    # 另一个与本表无关的重复事件（例如另一张表的 D02/Na）
    for error_type in ("DUPLICATE_SAMPLE_ION", "DUPLICATE_SAMPLE_ID"):
        report.add(
            ConfirmationItem(
                error_type=error_type,
                message="D02 Na 两条（另一事件）",
                sheet="Sheet2",
                sample_id="D02",
                ion="Na",
            )
        )

    resolved = resolve_duplicate_events(table, _all_resolutions(table), report)

    assert resolved.is_ready_for_computation is True
    unresolved = report.unresolved_items
    assert unresolved, "另一事件的重复问题不应被顺带清除"
    assert {item.sample_id for item in unresolved} == {"D02"}
    assert {item.sheet for item in unresolved} == {"Sheet2"}


def test_resolution_can_exclude_an_ion_explicitly(tmp_path):
    book = _book_with_duplicate_samples(tmp_path)
    table = _duplicate_table(book)
    resolved = resolve_duplicate_events(
        table, _all_resolutions(table, exclude={"Na"}), DetectionReport()
    )
    assert resolved.query("D01", "Na") is None
    assert resolved.is_ready_for_computation is True


def test_resolution_requires_every_duplicate_group(tmp_path):
    book = _book_with_duplicate_samples(tmp_path)
    table = _duplicate_table(book)
    na_only = [
        DuplicateResolution("D01", "Na", table.query_all("D01", "Na")[0].trace_id, "测试用户")
    ]
    with pytest.raises(ValueError):
        table.resolve_duplicates(na_only)


def test_resolution_rejects_unknown_trace_id(tmp_path):
    book = _book_with_duplicate_samples(tmp_path)
    table = _duplicate_table(book)
    resolutions = _all_resolutions(table)
    resolutions[0] = DuplicateResolution(
        resolutions[0].sample_id,
        resolutions[0].ion,
        "a" * 12 + ":Sheet1!Z9",
        "测试用户",
    )
    with pytest.raises(ValueError):
        table.resolve_duplicates(resolutions)


def test_resolution_requires_user_name():
    with pytest.raises(ValueError):
        DuplicateResolution("D01", "Na", None, confirmed_by="")
    with pytest.raises(ValueError):
        DuplicateResolution("D01", "Na", None, confirmed_by="   ")


# =====================================================================
# explain_with_trace
# =====================================================================
def test_explain_with_trace_after_resolution(tmp_path):
    book = _book_with_duplicate_samples(tmp_path)
    table = _duplicate_table(book)
    resolved = resolve_duplicate_events(table, _all_resolutions(table), DetectionReport())
    source, units, meq = _cbe_inputs()
    result = compute_cbe_verified(
        source, units, meq, trace_table=resolved, detection_report=DetectionReport()
    )

    explanation = result.explain_with_trace("D01", resolved)
    ions = {item["ion"]: item for item in explanation["ions"]}
    assert ions["Na"]["trace_status"] == "ok"
    assert ions["Na"]["cell_address"] == "B2"
    assert ions["Na"]["sheet"] == "Sheet1"
    assert ions["Na"]["trace_id"] == resolved.query("D01", "Na").trace_id
    assert explanation["cbe_pct"] == pytest.approx(-1.1786, abs=1e-4)


def test_explain_with_trace_marks_missing_source(tmp_path):
    book = _book_with_duplicate_samples(tmp_path)
    table = _duplicate_table(book)
    resolved = resolve_duplicate_events(table, _all_resolutions(table), DetectionReport())
    partial = TraceTable(
        records=tuple(r for r in resolved.records if r.ion != "K"),
        resolutions=resolved.resolutions,
    )

    source, units, meq = _cbe_inputs()
    result = compute_cbe_verified(
        source, units, meq, trace_table=resolved, detection_report=DetectionReport()
    )
    explanation = result.explain_with_trace("D01", partial)
    ions = {item["ion"]: item for item in explanation["ions"]}
    assert ions["K"]["trace_status"] == "无来源记录"
    assert ions["K"]["cell_address"] is None
    assert ions["Na"]["trace_status"] == "ok"


def test_explain_with_trace_keeps_formula_and_cached_value(tmp_path):
    header = ["样品编号", *ION_ORDER]
    values = ["D01", "=B10*1.4", 5, 60, 20, 300, 90, 80, 10, 1]
    path = write_xlsx(tmp_path / "formula_trace.xlsx", [header, values])
    book = io_excel.read_workbook(path)
    ion_columns = {index + 2: ion for index, ion in enumerate(ION_ORDER)}
    table = build_traces(
        book.sheets[0],
        file_sha256=book.sha256,
        ion_columns=ion_columns,
        header_texts={column: ion for column, ion in ion_columns.items()},
        mapping_methods={column: "exact" for column in ion_columns},
        sample_ids={2: "D01"},
        unit_by_column={column: "mg/L" for column in ion_columns},
    )
    source, units, meq = _cbe_inputs()
    result = compute_cbe_verified(
        source, units, meq, trace_table=table, detection_report=DetectionReport()
    )
    explanation = result.explain_with_trace("D01", table)
    ions = {item["ion"]: item for item in explanation["ions"]}
    assert ions["Na"]["is_formula"] is True
    assert ions["Na"]["formula"] == "=B10*1.4"
    assert ions["Na"]["cached_value"] is None
    assert ions["Na"]["raw_text"] == "=B10*1.4"


# =====================================================================
# DetectionReport 本身
# =====================================================================
def test_detection_report_add_is_idempotent_and_blocks():
    report = DetectionReport()
    item = ConfirmationItem(
        error_type="DUPLICATE_SAMPLE_ION",
        message="D01 Na 两条",
        sheet="Sheet1",
        sample_id="D01",
        ion="Na",
        conflicting_cells=("B2", "B3"),
    )
    report.add(item)
    report.add(item)
    assert len(report.items) == 1
    assert report.requires_manual_confirmation is True

    with pytest.raises(ValueError):
        report.mark_resolved(sheet="Sheet1", sample_id="D01", ion="Na", confirmed_by="")
    assert report.mark_resolved(
        sheet="Sheet1", sample_id="D01", ion="Na", confirmed_by="测试用户", note="确认"
    )
    assert report.requires_manual_confirmation is False


def test_verified_result_can_be_constructed_for_trace_tests():
    source, units, meq = _cbe_inputs()
    result = compute_cbe_verified(source, units, meq, **_clean_context(meq))
    assert isinstance(result, VerifiedCBEResult)
    assert result.explain("D01")["status"] == "合格"