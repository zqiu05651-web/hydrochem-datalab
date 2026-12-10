"""trace.py 测试：单元格级追溯、跨文件 trace_id、原始文本/解析值分离、公式。"""

from __future__ import annotations

import pytest

import io_excel
import trace as trace_module
from _excel_fixtures import write_xlsx
from trace import (
    TraceIdFormatError,
    build_traces,
    parse_numeric,
    parse_trace_id,
    trace_id_for,
)


def _standard_book(tmp_path, name="trace_std.xlsx"):
    rows = [
        ["样品编号", "Na⁺ (mg/L)", "Ca²⁺ (mg/L)"],
        ["D01", 100, 60],
        ["D02", " 12.50 ", "<0.05"],
    ]
    path = write_xlsx(tmp_path / name, rows)
    return io_excel.read_workbook(path)


def _build(book):
    sheet = book.sheets[0]
    return build_traces(
        sheet,
        file_sha256=book.sha256,
        ion_columns={2: "Na", 3: "Ca"},
        header_texts={2: "Na⁺ (mg/L)", 3: "Ca²⁺ (mg/L)"},
        mapping_methods={2: "exact", 3: "exact"},
        sample_ids={2: "D01", 3: "D02"},
        unit_by_column={2: "mg/L", 3: "mg/L"},
    )


def test_trace_points_to_excel_cell(tmp_path):
    book = _standard_book(tmp_path)
    table = _build(book)
    record = table.query("D01", "Na")

    assert record is not None
    assert record.sheet == "Sheet1"
    assert record.excel_row == 2
    assert record.excel_column == 2
    assert record.excel_column_letter == "B"
    assert record.cell_address == "B2"
    assert record.trace_id == trace_id_for(book.sha256, "Sheet1", "B2")
    assert record.trace_id.startswith(book.sha256[:12] + ":")
    assert record.raw_text == "100"
    assert record.parsed_value == pytest.approx(100.0)
    assert record.parse_status == "ok"
    assert record.raw_unit == "mg/L"
    assert record.mapping_source == "Na⁺ (mg/L)"
    assert record.mapping_method == "exact"
    assert record.formula is None
    assert record.is_formula is False


def test_raw_text_and_parsed_value_are_separate(tmp_path):
    table = _build(_standard_book(tmp_path))
    record = table.query("D02", "Na")
    assert record.raw_text == " 12.50 "  # 原始文本保留空格
    assert record.parsed_value == pytest.approx(12.5)
    assert record.parse_status == "ok"


def test_non_numeric_is_kept_not_interpreted(tmp_path):
    table = _build(_standard_book(tmp_path))
    record = table.query("D02", "Ca")
    assert record.raw_text == "<0.05"
    assert record.parsed_value is None
    assert record.parse_status == "non_numeric"  # BDL 解释留给 2b


def test_dataframe_roundtrip_and_queries(tmp_path):
    table = _build(_standard_book(tmp_path))
    frame = table.to_dataframe()

    assert list(frame.columns) == list(trace_module.TRACE_COLUMNS)
    assert len(frame) == 4
    assert set(table.ions_of("D01")) == {"Na", "Ca"}
    assert len(table.by_sample("D02")) == 2
    assert table.query("不存在", "Na") is None
    assert len(table) == 4


def test_formula_cell_trace(tmp_path):
    rows = [
        ["样品编号", "Na", "Na×1.4"],
        ["D01", 100, "=B2*1.4"],
    ]
    path = write_xlsx(tmp_path / "trace_formula.xlsx", rows)
    book = io_excel.read_workbook(path)
    sheet = book.sheets[0]

    table = build_traces(
        sheet,
        file_sha256=book.sha256,
        ion_columns={3: "Na"},
        header_texts={3: "Na×1.4"},
        mapping_methods={3: "manual"},
        sample_ids={2: "D01"},
        unit_by_column={3: None},
    )
    record = table.query("D01", "Na")
    assert record.formula == "=B2*1.4"
    assert record.is_formula is True
    assert record.cached_value is None  # openpyxl 不计算
    assert record.parse_status == "formula_no_cache"
    assert record.parsed_value is None
    assert record.raw_unit is None


def test_empty_trace_table():
    table = trace_module.TraceTable(records=())
    assert len(table) == 0
    assert table.to_dataframe().columns.tolist() == list(trace_module.TRACE_COLUMNS)
    assert table.query("D01", "Na") is None
    assert table.blocking_reasons == ()
    assert table.is_ready_for_computation is True


# =====================================================================
# trace_id：跨文件唯一 + 反解
# =====================================================================
def test_trace_id_differs_between_workbooks(tmp_path):
    rows_a = [["样品编号", "Na"], ["D01", 100]]
    rows_b = [["样品编号", "Na"], ["D01", 120]]  # 内容不同 → SHA256 不同
    book_a = io_excel.read_workbook(write_xlsx(tmp_path / "a.xlsx", rows_a))
    book_b = io_excel.read_workbook(write_xlsx(tmp_path / "b.xlsx", rows_b))
    assert book_a.sha256 != book_b.sha256

    table_a = build_traces(
        book_a.sheets[0],
        file_sha256=book_a.sha256,
        ion_columns={2: "Na"},
        header_texts={2: "Na"},
        mapping_methods={2: "exact"},
        sample_ids={2: "D01"},
    )
    table_b = build_traces(
        book_b.sheets[0],
        file_sha256=book_b.sha256,
        ion_columns={2: "Na"},
        header_texts={2: "Na"},
        mapping_methods={2: "exact"},
        sample_ids={2: "D01"},
    )
    trace_a = table_a.query("D01", "Na")
    trace_b = table_b.query("D01", "Na")
    assert trace_a.cell_address == trace_b.cell_address == "B2"
    assert trace_a.trace_id != trace_b.trace_id
    assert trace_a.trace_id.startswith(book_a.sha256[:12] + ":")
    assert trace_b.trace_id.startswith(book_b.sha256[:12] + ":")


def test_parse_trace_id_roundtrip(tmp_path):
    book = _standard_book(tmp_path)
    table = _build(book)
    record = table.query("D01", "Na")

    parsed = parse_trace_id(record.trace_id)
    assert parsed.file_sha256_prefix == book.sha256[:12]
    assert parsed.sheet == "Sheet1"
    assert parsed.address == "B2"
    assert parsed.to_dict() == {
        "file_sha256_prefix": book.sha256[:12],
        "sheet": "Sheet1",
        "address": "B2",
    }


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "Sheet1!B2",
        "zzzzzzzzzzzz:Sheet1!B2",
        "a1b2c3d4e5f6:Sheet1",
        "a1b2c3d4e5f6:!B2",
        "a1b2c3d4e5f6:Sheet1!b2",
        "a1b2c3d4e5f6:Sheet1!0",
    ],
)
def test_parse_trace_id_rejects_malformed(bad):
    with pytest.raises(TraceIdFormatError):
        parse_trace_id(bad)


def test_trace_id_for_validates_inputs():
    valid_sha = "a" * 64
    assert trace_id_for(valid_sha, "Sheet1", "B5") == "aaaaaaaaaaaa:Sheet1!B5"
    with pytest.raises(TraceIdFormatError):
        trace_id_for("tooshort", "Sheet1", "B5")
    with pytest.raises(TraceIdFormatError):
        trace_id_for(valid_sha, "", "B5")
    with pytest.raises(TraceIdFormatError):
        trace_id_for(valid_sha, "Sheet1", "B0")


def test_build_traces_requires_real_sha(tmp_path):
    book = _standard_book(tmp_path)
    with pytest.raises(TraceIdFormatError):
        build_traces(
            book.sheets[0],
            file_sha256="not-a-sha",
            ion_columns={2: "Na"},
            header_texts={2: "Na"},
            mapping_methods={2: "exact"},
            sample_ids={2: "D01"},
        )


@pytest.mark.parametrize(
    "value, cached, is_formula, expected, status",
    [
        (12.5, None, False, 12.5, "ok"),
        ("  12.5  ", None, False, 12.5, "ok"),
        ("abc", None, False, None, "non_numeric"),
        ("", None, False, None, "empty"),
        (None, 99.0, True, 99.0, "formula"),
        (None, None, True, None, "formula_no_cache"),
        (float("nan"), None, False, None, "non_numeric"),
        (True, None, False, None, "non_numeric"),
    ],
)
def test_parse_numeric_rules(value, cached, is_formula, expected, status):
    parsed, got_status = parse_numeric(value, is_formula=is_formula, cached_value=cached)
    assert got_status == status
    if expected is None:
        assert parsed is None
    else:
        assert parsed == pytest.approx(expected)