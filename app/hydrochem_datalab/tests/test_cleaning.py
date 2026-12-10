"""core/cleaning.py 测试：BDL 识别/替代、只标记不改数、单位与 K+Na、门禁联动。"""

from __future__ import annotations

import math

import pandas as pd
import pytest

import io_excel
from _excel_fixtures import write_xlsx
from column_mapper import map_headers
from core.cleaning import (
    BDL_METHOD_HALF,
    BDL_METHOD_LIMIT,
    BDL_METHOD_ZERO,
    CleaningIssue,
    bdl_replacement_value,
    clean_records,
    detect_bdl,
)
from core.consistency import UnconfirmedIssueError, verify_meq_consistency
from core.duplicate_utils import MultipleMatchError
from core.units import UnitError, convert_dataframe
from detection_report import DetectionReport
from trace import build_traces


@pytest.mark.parametrize(
    "text, expected_limit",
    [
        ("<0.05", 0.05),
        ("< 0.01", 0.01),
        ("＜0.05", 0.05),
        ("≤0.02", 0.02),
    ],
)
def test_detect_bdl_with_limit(text, expected_limit):
    detection = detect_bdl(text)
    assert detection.is_bdl is True
    assert detection.token_type == "less_than"
    assert detection.limit_parsed is True
    assert detection.detection_limit == pytest.approx(expected_limit)


@pytest.mark.parametrize("text", ["ND", "N.D.", "n.d.", "nd"])
def test_detect_bdl_english(text):
    detection = detect_bdl(text)
    assert detection.is_bdl is True
    assert detection.token_type == "nd_en"
    assert detection.limit_parsed is False


def test_detect_bdl_chinese_and_dash():
    assert detect_bdl("未检出").token_type == "nd_zh"
    for dash in ("—", "–", "−", "-"):
        assert detect_bdl(dash).is_bdl is True


def test_detect_bdl_normal_values():
    assert detect_bdl("12.5").is_bdl is False
    assert detect_bdl("").is_bdl is False
    assert detect_bdl(None).is_bdl is False


@pytest.mark.parametrize("text", ["<检出限", "＜检出限", " < 检出限 ", "＜ 检出限 "])
def test_detect_unknown_numeric_limit_bdl_preserves_raw_text(text):
    detection = detect_bdl(text)
    assert detection.raw_text == text
    assert detection.is_bdl is True
    assert detection.token_type == "unknown_limit"
    assert detection.detection_limit is None
    assert detection.limit_parsed is False


def test_numeric_limit_bdl_remains_distinct_from_unknown_limit():
    detection = detect_bdl("<0.05")
    assert detection.token_type == "less_than"
    assert detection.detection_limit == pytest.approx(0.05)


def test_bdl_replacement_methods():
    detection = detect_bdl("<0.05")
    assert bdl_replacement_value(detection, BDL_METHOD_ZERO) == (0.0, "按方式 0 替代为 0")
    assert bdl_replacement_value(detection, BDL_METHOD_HALF)[0] == pytest.approx(0.025)
    assert bdl_replacement_value(detection, BDL_METHOD_LIMIT)[0] == pytest.approx(0.05)


def test_bdl_replacement_without_limit():
    nd = detect_bdl("ND")
    value, reason = bdl_replacement_value(nd, BDL_METHOD_HALF)
    assert value is None
    assert "无法解析检出限" in reason
    assert bdl_replacement_value(nd, BDL_METHOD_ZERO)[0] == 0.0


@pytest.mark.parametrize("method", [BDL_METHOD_ZERO, BDL_METHOD_HALF, BDL_METHOD_LIMIT])
def test_unknown_limit_bdl_is_never_replaced(tmp_path, method):
    path = write_xlsx(
        tmp_path / "unknown_limit.xlsx",
        [["样品编号", "Na (mg/L)", "Ca (mg/L)", "Cl (mg/L)"], ["D01", 100, "<检出限", 90]],
    )
    book = io_excel.read_workbook(path)
    traces = build_traces(
        book.sheets[0],
        file_sha256=book.sha256,
        ion_columns={2: "Na", 3: "Ca", 4: "Cl"},
        header_texts={2: "Na", 3: "Ca", 4: "Cl"},
        mapping_methods={2: "exact", 3: "exact", 4: "exact"},
        sample_ids={2: "D01"},
        unit_by_column={2: "mg/L", 3: "mg/L", 4: "mg/L"},
    )
    report = DetectionReport()
    result = clean_records(traces, bdl_method=method, detection_report=report)
    record = result.query("D01", "Ca")

    assert record.raw_text == "<检出限"
    assert record.is_bdl is True
    assert record.analysis_value is None
    assert record.bdl_replacement_value is None
    assert record.is_bdl_replacement is False
    assert record.value_type != "BDL_replacement"
    assert record.issue_type == "UNPARSEABLE_BDL"
    assert record.requires_confirmation is True
    assert any(issue.error_type == "UNPARSEABLE_BDL" for issue in report.unresolved_items)


def test_bdl_replacement_rejects_unknown_method():
    with pytest.raises(ValueError):
        bdl_replacement_value(detect_bdl("<0.05"), 9)


# =====================================================================
# 真实 Excel → trace → cleaning
# =====================================================================
def _book(tmp_path):
    rows = [
        ["样品编号", "Na", "Ca", "Cl"],
        ["D01", 100, "<0.05", "ND"],
        ["D02", "=B2*1.4", -5, None],
        ["D03", 110, 58, "—"],
    ]
    return io_excel.read_workbook(write_xlsx(tmp_path / "clean.xlsx", rows))


def _traces(book):
    return build_traces(
        book.sheets[0],
        file_sha256=book.sha256,
        ion_columns={2: "Na", 3: "Ca", 4: "Cl"},
        header_texts={2: "Na", 3: "Ca", 4: "Cl"},
        mapping_methods={2: "exact", 3: "exact", 4: "exact"},
        sample_ids={2: "D01", 3: "D02", 4: "D03"},
        unit_by_column={2: "mg/L", 3: "mg/L", 4: "mg/L"},
    )


def test_clean_records_preserves_trace_and_raw_text(tmp_path):
    traces = _traces(_book(tmp_path))
    before = list(traces.records)
    result = clean_records(traces, bdl_method=BDL_METHOD_ZERO, batch_id="B-TEST")

    assert list(traces.records) == before  # 不修改 trace
    record = result.query("D01", "Ca")
    assert record.is_bdl is True
    assert record.raw_text == "<0.05"
    assert math.isnan(record.parsed_value)
    assert record.detection_limit == pytest.approx(0.05)
    assert record.analysis_value == 0.0
    assert record.is_bdl_replacement is True
    assert record.bdl_replacement_value == 0.0
    assert record.value_type == "BDL_replacement"
    assert record.batch_id == "B-TEST"
    assert record.processed_at


def test_bdl_method_half_and_limit(tmp_path):
    traces = _traces(_book(tmp_path))
    half = clean_records(traces, bdl_method=BDL_METHOD_HALF).query("D01", "Ca")
    limit = clean_records(traces, bdl_method=BDL_METHOD_LIMIT).query("D01", "Ca")
    assert half.analysis_value == pytest.approx(0.025)
    assert limit.analysis_value == pytest.approx(0.05)


def test_unparseable_bdl_requires_limit(tmp_path):
    traces = _traces(_book(tmp_path))
    report = DetectionReport()
    result = clean_records(traces, bdl_method=BDL_METHOD_HALF, detection_report=report)

    record = result.query("D01", "Cl")  # ND
    assert record.is_bdl is True
    assert record.analysis_value is None
    assert record.issue_type == "UNPARSEABLE_BDL"
    assert record.requires_confirmation is True
    assert any(issue.issue_type == "UNPARSEABLE_BDL" for issue in result.issues)
    assert report.requires_manual_confirmation is True


def test_negative_and_empty_only_marked(tmp_path):
    traces = _traces(_book(tmp_path))
    result = clean_records(traces)
    negative = result.query("D02", "Ca")
    assert negative.analysis_value == -5  # 未被改成 0
    assert negative.issue_type == "NEGATIVE_VALUE"
    assert negative.requires_confirmation is False

    empty = result.query("D02", "Cl")
    assert empty.analysis_value is None
    assert empty.issue_type == "EMPTY_VALUE"


def test_formula_cell_is_flagged_not_treated_as_measured(tmp_path):
    traces = _traces(_book(tmp_path))
    report = DetectionReport()
    result = clean_records(traces, detection_report=report)
    record = result.query("D02", "Na")

    assert record.value_type == "formula_derived"
    assert record.issue_type == "FORMULA_DERIVED"
    assert record.requires_confirmation is True
    assert report.requires_manual_confirmation is True


def test_missing_unit_blocks(tmp_path):
    traces = _traces(_book(tmp_path))
    report = DetectionReport()
    result = clean_records(
        traces,
        unit_status={"Na": "header", "Ca": "header", "Cl": "missing"},
        detection_report=report,
    )
    cl = result.query("D01", "Cl")
    assert cl.unit_status == "missing"
    assert cl.effective_unit is None
    assert cl.requires_confirmation is True

    source = pd.DataFrame([{"Na": 100.0, "Ca": 60.0, "Cl": 90.0}], index=["D01"])
    units = {"Na": "mg/L", "Ca": "mg/L", "Cl": "mg/L"}
    meq = convert_dataframe(source, units, "meq/L")
    with pytest.raises(UnconfirmedIssueError):
        verify_meq_consistency(
            source, units, meq, trace_table=traces, detection_report=report
        )


def test_confirmed_unit_does_not_block(tmp_path):
    traces = _traces(_book(tmp_path))
    report = DetectionReport()
    result = clean_records(
        traces,
        unit_status={"Na": "confirmed", "Ca": "confirmed", "Cl": "confirmed"},
        unit_confirmed_values={"Na": "mg/L", "Ca": "mg/L", "Cl": "mg/L"},
        unit_confirmed_by={"Na": "测试用户", "Ca": "测试用户", "Cl": "测试用户"},
        detection_report=report,
    )
    # 该样例里 D02 的 Na 是公式单元格，属于另一类待确认问题；确认它后应不再阻塞
    report.mark_resolved(
        sheet="Sheet1",
        sample_id="D02",
        ion="Na",
        error_type="FORMULA_DERIVED",
        confirmed_by="测试用户",
        note="已核对公式依据",
    )
    assert report.requires_manual_confirmation is False
    assert result.query("D01", "Cl").unit_confirmed_by == "测试用户"
    assert result.query("D01", "Cl").effective_unit == "mg/L"


def test_k_na_combined_column_blocks(tmp_path):
    traces = _traces(_book(tmp_path))
    mapping = map_headers(["样品编号", "K+Na (mg/L)", "Ca (mg/L)"])
    report = DetectionReport()
    result = clean_records(traces, mapping_report=mapping, detection_report=report)

    assert result.combined_columns == ("K+Na (mg/L)",)
    assert any(issue.issue_type == "K_NA_COMBINED" for issue in result.issues)
    assert report.requires_manual_confirmation is True


def test_duplicate_samples_recorded(tmp_path):
    rows = [
        ["样品编号", "Na", "Ca"],
        ["D01", 100, 60],
        ["D01", 120, 55],
    ]
    book = io_excel.read_workbook(write_xlsx(tmp_path / "dup.xlsx", rows))
    traces = build_traces(
        book.sheets[0],
        file_sha256=book.sha256,
        ion_columns={2: "Na", 3: "Ca"},
        header_texts={2: "Na", 3: "Ca"},
        mapping_methods={2: "exact", 3: "exact"},
        sample_ids={2: "D01", 3: "D01"},
        unit_by_column={2: "mg/L", 3: "mg/L"},
    )
    report = DetectionReport()
    result = clean_records(traces, detection_report=report)
    assert any(issue.issue_type == "DUPLICATE_SAMPLE_ID" for issue in result.issues)
    assert report.requires_manual_confirmation is True


def test_result_dataframe_and_blocking_reasons(tmp_path):
    traces = _traces(_book(tmp_path))
    report = DetectionReport()
    result = clean_records(traces, bdl_method=BDL_METHOD_HALF, detection_report=report)
    frame = result.to_dataframe()
    assert "raw_text" in frame.columns and "analysis_value" in frame.columns
    assert len(frame) == 9
    assert result.blocking_reasons
    assert result.bdl_count == 3  # <0.05、ND、—


def test_clean_records_validates_input(tmp_path):
    with pytest.raises(TypeError):
        clean_records(None)
    traces = _traces(_book(tmp_path))
    with pytest.raises(ValueError):
        clean_records(traces, bdl_method=7)


def test_cleaning_issue_is_detection_compatible():
    issue = CleaningIssue(
        issue_type="UNIT_MISSING",
        message="缺少单位",
        ion="Cl",
        requires_confirmation=True,
    )
    payload = issue.to_dict()
    assert payload["error_type"] == "UNIT_MISSING"
    assert payload["requires_manual_confirmation"] is True
    assert payload["conflicting_cells"] == []


# =====================================================================
# 重复查询：与 TraceTable 一致，不得静默返回第一条
# =====================================================================
def _duplicate_cleaning(tmp_path):
    rows = [
        ["样品编号", "Na", "Ca"],
        ["D01", 100, 60],
        ["D01", 120, 55],
    ]
    book = io_excel.read_workbook(write_xlsx(tmp_path / "clean_dup.xlsx", rows))
    traces = build_traces(
        book.sheets[0],
        file_sha256=book.sha256,
        ion_columns={2: "Na", 3: "Ca"},
        header_texts={2: "Na", 3: "Ca"},
        mapping_methods={2: "exact", 3: "exact"},
        sample_ids={2: "D01", 3: "D01"},
        unit_by_column={2: "mg/L", 3: "mg/L"},
    )
    return clean_records(traces)


def test_cleaning_query_unique_returns_record(tmp_path):
    result = clean_records(_traces(_book(tmp_path)))
    record = result.query("D01", "Na")
    assert record is not None and record.cell_address == "B2"
    assert result.query("D99", "Na") is None


def test_cleaning_query_duplicate_raises(tmp_path):
    result = _duplicate_cleaning(tmp_path)
    with pytest.raises(MultipleMatchError) as excinfo:
        result.query("D01", "Na")
    assert excinfo.value.count == 2
    assert excinfo.value.sample_id == "D01"
    assert excinfo.value.ion == "Na"


def test_cleaning_query_all_keeps_both_sources(tmp_path):
    result = _duplicate_cleaning(tmp_path)
    records = result.query_all("D01", "Na")
    assert len(records) == 2
    assert {record.cell_address for record in records} == {"B2", "B3"}
    assert len({record.trace_id for record in records}) == 2
    assert {record.raw_text for record in records} == {"100", "120"}
    # 与 TraceTable 行为一致：同样抛重复异常（异常类型不同，规则一致）
    traces = build_traces(
        io_excel.read_workbook(
            write_xlsx(
                tmp_path / "clean_dup2.xlsx",
                [["样品编号", "Na"], ["D01", 100], ["D01", 120]],
            )
        ).sheets[0],
        file_sha256="a" * 64,
        ion_columns={2: "Na"},
        header_texts={2: "Na"},
        mapping_methods={2: "exact"},
        sample_ids={2: "D01", 3: "D01"},
        unit_by_column={2: "mg/L"},
    )
    from trace import DuplicateSampleError

    with pytest.raises(DuplicateSampleError):
        traces.query("D01", "Na")


# =====================================================================
# 单位确认值
# =====================================================================
def _no_unit_traces(tmp_path):
    rows = [
        ["样品编号", "Na", "Ca"],
        ["D01", 100, 60],
    ]
    book = io_excel.read_workbook(write_xlsx(tmp_path / "no_unit.xlsx", rows))
    return build_traces(
        book.sheets[0],
        file_sha256=book.sha256,
        ion_columns={2: "Na", 3: "Ca"},
        header_texts={2: "Na", 3: "Ca"},
        mapping_methods={2: "exact", 3: "exact"},
        sample_ids={2: "D01"},
        unit_by_column={2: None, 3: None},
    )


def test_confirmed_unit_saves_value_without_header_unit(tmp_path):
    traces = _no_unit_traces(tmp_path)
    result = clean_records(
        traces,
        unit_confirmed_values={"Na": "mg/L", "Ca": "mmol/L"},
        unit_confirmed_by={"Na": "张三", "Ca": "张三"},
        unit_confirmed_at="2026-11-23T21:30:00+08:00",
    )
    na = result.query("D01", "Na")
    assert na.raw_unit is None
    assert na.unit_status == "confirmed"
    assert na.unit_confirmed_value == "mg/L"
    assert na.unit_confirmed_by == "张三"
    assert na.unit_confirmed_at == "2026-11-23T21:30:00+08:00"
    assert na.effective_unit == "mg/L"

    ca = result.query("D01", "Ca")
    assert ca.effective_unit == "mmol/L"  # 大小写规范化


def test_confirmed_unit_rejects_illegal_value(tmp_path):
    traces = _no_unit_traces(tmp_path)
    with pytest.raises(UnitError):
        clean_records(traces, unit_confirmed_values={"Na": "ppm"})
    with pytest.raises(UnitError):
        clean_records(traces, unit_confirmed_values={"Na": "g/L"})


def test_confirmed_status_without_value_raises(tmp_path):
    traces = _no_unit_traces(tmp_path)
    with pytest.raises(ValueError):
        clean_records(traces, unit_status={"Na": "confirmed", "Ca": "confirmed"})


def test_unconfirmed_no_header_unit_stays_blocking(tmp_path):
    traces = _no_unit_traces(tmp_path)
    report = DetectionReport()
    result = clean_records(traces, detection_report=report)
    na = result.query("D01", "Na")
    assert na.effective_unit is None
    assert na.unit_status == "missing"
    assert na.requires_confirmation is True
    assert report.requires_manual_confirmation is True


def test_raw_unit_is_preserved_when_user_confirms_different_unit(tmp_path):
    traces = _traces(_book(tmp_path))  # 表头单位 mg/L
    result = clean_records(
        traces,
        unit_confirmed_values={"Na": "meq/L", "Ca": "meq/L", "Cl": "meq/L"},
        unit_confirmed_by={"Na": "李四", "Ca": "李四", "Cl": "李四"},
    )
    na = result.query("D01", "Na")
    assert na.raw_unit == "mg/L"       # 原始识别值不被覆盖
    assert na.unit_confirmed_value == "meq/L"
    assert na.effective_unit == "meq/L"
