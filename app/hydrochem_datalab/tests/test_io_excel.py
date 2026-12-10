"""io_excel.py 测试：真实 xlsx/xls 文件、SHA256、合并单元格、公式、错误路径。"""

from __future__ import annotations

import hashlib
import sys
from dataclasses import replace

import pytest

import io_excel
from io_excel import (
    CorruptExcelError,
    EngineUnavailableError,
    MissingExcelFileError,
    UnsupportedExcelFormatError,
    cell_address,
    column_letter,
    read_workbook,
    sha256_of_file,
)
from _excel_fixtures import (
    make_no_sheet_workbook,
    standard_rows,
    write_corrupt_file,
    write_xls,
    write_xlsx,
)


# =====================================================================
# 基础读取与文件身份
# =====================================================================
def test_read_standard_xlsx_keeps_raw_positions(tmp_path):
    path = write_xlsx(tmp_path / "standard.xlsx", standard_rows())
    book = read_workbook(path)

    assert book.filename == "standard.xlsx"
    assert book.extension == ".xlsx"
    assert book.engine == "openpyxl"
    assert book.file_size == path.stat().st_size
    assert book.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert book.sheet_names == ("Sheet1",)

    sheet = book.sheets[0]
    assert (sheet.max_row, sheet.max_column) == (4, 8)
    name_cell = sheet.cell(2, 1)
    assert name_cell.raw_text == "D01"
    assert name_cell.address == "A2"
    assert name_cell.letter == "A"
    value_cell = sheet.cell(2, 2)
    assert value_cell.numeric_value() == pytest.approx(100.0)
    assert value_cell.address == "B2"
    assert value_cell.row == 2 and value_cell.column == 2
    assert value_cell.sheet == "Sheet1"


def test_sha256_helper_matches_hashlib(tmp_path):
    path = tmp_path / "blob.xlsx"
    path.write_bytes(b"hello-hydrochem")
    assert sha256_of_file(path) == hashlib.sha256(b"hello-hydrochem").hexdigest()


def test_original_file_is_not_modified(tmp_path):
    path = write_xlsx(tmp_path / "immutable.xlsx", standard_rows())
    before_bytes = path.read_bytes()
    before_hash = hashlib.sha256(before_bytes).hexdigest()
    before_mtime = path.stat().st_mtime_ns

    read_workbook(path)
    read_workbook(path)

    after_bytes = path.read_bytes()
    assert after_bytes == before_bytes
    assert hashlib.sha256(after_bytes).hexdigest() == before_hash
    assert path.stat().st_mtime_ns == before_mtime


def test_multi_sheet_keeps_order(tmp_path):
    path = write_xlsx(
        tmp_path / "multi.xlsx",
        standard_rows(),
        sheet_name="地下水",
        extra_sheets={"地表水": [["样品编号", "Na⁺ (mg/L)"], ["S01", 50]]},
    )
    book = read_workbook(path)
    assert book.sheet_names == ("地下水", "地表水")
    assert [sheet.index for sheet in book.sheets] == [0, 1]
    assert book.sheet("地表水").cell(2, 2).value == 50
    with pytest.raises(io_excel.ExcelReadError):
        book.sheet("不存在")


def test_empty_sheet(tmp_path):
    path = write_xlsx(tmp_path / "empty_sheet.xlsx", [[None]])
    book = read_workbook(path)
    sheet = book.sheets[0]
    assert sheet.is_empty
    assert (sheet.max_row, sheet.max_column) == (0, 0)
    assert book.is_empty


def test_workbook_without_sheets(tmp_path):
    path = make_no_sheet_workbook(tmp_path / "no_sheets.xlsx")
    book = read_workbook(path)
    assert book.sheet_names == ()
    assert book.is_empty


# =====================================================================
# 错误路径
# =====================================================================
def test_missing_file_raises():
    with pytest.raises(MissingExcelFileError):
        read_workbook("不存在的文件.xlsx")


def test_unsupported_extension(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(UnsupportedExcelFormatError):
        read_workbook(path)


def test_corrupt_xlsx_raises_clear_error(tmp_path):
    path = write_corrupt_file(tmp_path / "fake.xlsx")
    with pytest.raises(CorruptExcelError):
        read_workbook(path)


def test_engine_mismatch_is_rejected(tmp_path):
    path = write_xlsx(tmp_path / "engine.xlsx", [["a"]])
    with pytest.raises(UnsupportedExcelFormatError):
        read_workbook(path, engine="xlrd")


def test_xls_without_xlrd_raises_engine_error(tmp_path, monkeypatch):
    path = tmp_path / "dummy.xls"
    path.write_bytes(b"not really xls")
    monkeypatch.setitem(sys.modules, "xlrd", None)
    with pytest.raises(EngineUnavailableError):
        read_workbook(path)


# =====================================================================
# 特殊工作表名 / 查找
# =====================================================================
def test_special_sheet_name_and_case_insensitive_lookup(tmp_path):
    path = write_xlsx(
        tmp_path / "names.xlsx",
        [["样品编号", "Na⁺ (mg/L)"], ["D01", 1]],
        sheet_name="地下水 2025-第1批（修正）",
    )
    book = read_workbook(path)
    assert book.sheet_names == ("地下水 2025-第1批（修正）",)
    assert book.sheet("地下水 2025-第1批（修正）").name == "地下水 2025-第1批（修正）"


def test_ambiguous_sheet_lookup_is_rejected(tmp_path):
    path = write_xlsx(
        tmp_path / "two.xlsx",
        [["a"]],
        sheet_name="SheetA",
        extra_sheets={"sheetb": [["b"]]},
    )
    book = read_workbook(path)
    sheets = list(book.sheets)
    # 人为构造仅大小写不同的两张表（Excel 本身不允许，这里验证查找逻辑）
    fake = replace(sheets[0], name="SheetA")
    fake_lower = replace(sheets[1], name="sheeta")
    forged = replace(book, sheets=(fake, fake_lower))
    with pytest.raises(io_excel.ExcelReadError):
        forged.find_sheet("SHEETA")


# =====================================================================
# 合并单元格 / 公式
# =====================================================================
def test_merged_header_is_expanded_without_touching_original(tmp_path):
    path = write_xlsx(
        tmp_path / "merged.xlsx",
        [["阳离子", None, "x"], ["Na", 100, 1]],
        merges=("A1:B1",),
    )
    book = read_workbook(path)
    sheet = book.sheets[0]

    assert len(sheet.merged_ranges) == 1
    assert sheet.merged_ranges[0]["address"] == "A1:B1"

    # 原始网格：B1 是合并区域的非锚点，没有值
    assert sheet.cell(1, 1).value == "阳离子"
    assert sheet.cell(1, 2).value is None

    expanded = sheet.expanded_grid()
    filled = expanded[0][1]
    assert filled.value == "阳离子"
    assert filled.is_merged is True
    assert filled.merged_anchor == "A1"
    # 原始网格没有被修改
    assert sheet.cell(1, 2).value is None


def test_formula_cells_keep_formula_and_cached_value(tmp_path):
    path = write_xlsx(
        tmp_path / "formula.xlsx",
        [["样品编号", "Na (mg/L)", "Na×1.4"], ["D01", 100, "=B2*1.4"]],
    )
    book = read_workbook(path)
    sheet = book.sheets[0]
    cell = sheet.cell(2, 3)

    assert cell.is_formula is True
    assert cell.formula == "=B2*1.4"
    assert cell.data_type == "f"
    assert cell.raw_text == "=B2*1.4"
    assert cell.cached_value is None  # openpyxl 不计算公式，真实 Excel 保存后才有缓存
    assert sheet.formulas == {"C2": "=B2*1.4"}


# =====================================================================
# 坐标工具
# =====================================================================
def test_column_letter_and_address():
    assert column_letter(1) == "A"
    assert column_letter(26) == "Z"
    assert column_letter(27) == "AA"
    assert column_letter(52) == "AZ"
    assert cell_address(7, 6) == "F7"
    with pytest.raises(ValueError):
        column_letter(0)


# =====================================================================
# .xls（依赖 xlrd / xlwt；缺少时跳过并说明）
# =====================================================================
def test_xls_read(tmp_path):
    pytest.importorskip("xlrd", reason="读取 .xls 需要 xlrd")
    pytest.importorskip("xlwt", reason="生成 .xls 测试夹具需要 xlwt")

    path = write_xls(tmp_path / "legacy.xls", [["样品编号", "Na"], ["D01", 100.0]])
    book = read_workbook(path)

    assert book.engine == "xlrd"
    assert book.sheets[0].formulas_available is False
    assert book.sheets[0].cell(2, 1).raw_text == "D01"
    assert book.sheets[0].cell(2, 2).value == pytest.approx(100.0)
    assert book.sheets[0].cell(2, 2).address == "B2"


def test_xls_corrupt_file(tmp_path):
    pytest.importorskip("xlrd", reason="读取 .xls 需要 xlrd")
    path = tmp_path / "broken.xls"
    path.write_bytes(b"definitely not a biff file")
    with pytest.raises(CorruptExcelError):
        read_workbook(path)