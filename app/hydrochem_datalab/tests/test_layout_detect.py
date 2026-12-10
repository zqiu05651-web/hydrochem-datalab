"""layout_detect.py 测试：横向/纵向/多层表头/不规则/未知，全部用真实 xlsx。"""

from __future__ import annotations

import json

import pytest

import io_excel
import layout_detect
from _excel_fixtures import (
    irregular_rows,
    multi_header_rows,
    standard_rows,
    titled_rows,
    vertical_rows,
    write_xlsx,
)


def _detect(path):
    book = io_excel.read_workbook(path)
    return book.sheets[0], layout_detect.detect_layout(book.sheets[0])


def _json_safe(payload):
    json.dumps(payload, ensure_ascii=False, default=str)


# =====================================================================
# A. 标准横向
# =====================================================================
def test_standard_horizontal_layout(tmp_path):
    sheet, report = _detect(write_xlsx(tmp_path / "std.xlsx", standard_rows()))

    assert report.layout_type == "horizontal"
    assert report.header_rows == (1,)
    assert report.unit_row is None
    assert (report.data_start_row, report.data_end_row) == (2, 4)
    assert (report.data_start_col, report.data_end_col) == (1, 8)
    assert report.confidence_level == "高"
    assert report.needs_confirmation is False

    assert report.sample_positions[0]["column"] == 1
    assert report.sample_positions[0]["header"] == "样品编号"
    assert report.ion_positions["Na"]["column"] == 2
    assert report.ion_positions["Na"]["letter"] == "B"
    assert report.ion_positions["SO4"]["letter"] == "H"
    assert report.units["Na"]["text"] == "mg/L"
    assert report.units["Na"]["source"] == "header"
    assert report.units["Na"]["supported"] is True

    # 原始位置可直接回到单元格
    assert sheet.cell(report.data_start_row, report.ion_positions["Na"]["column"]).value == 100
    _json_safe(report.to_dict())


# =====================================================================
# B. 标题 + 空行：表头不在第 1 行
# =====================================================================
def test_titled_table_finds_header_at_row_3(tmp_path):
    sheet, report = _detect(write_xlsx(tmp_path / "titled.xlsx", titled_rows()))

    assert report.header_rows == (3,)
    assert (report.data_start_row, report.data_end_row) == (4, 5)
    assert report.confidence_level == "高"
    assert any("第 3 行" in item for item in report.evidence)
    # 标题行被登记为"未识别区域"，没有被当成样品行
    rows = [area["row"] for area in report.unrecognized_areas]
    assert 1 in rows


# =====================================================================
# C. 纵向：离子为行、样品为列
# =====================================================================
def test_vertical_layout(tmp_path):
    sheet, report = _detect(write_xlsx(tmp_path / "vertical.xlsx", vertical_rows()))

    assert report.layout_type == "vertical"
    assert report.layout_type_label.startswith("纵向")
    assert (report.data_start_row, report.data_end_row) == (2, 8)
    assert (report.data_start_col, report.data_end_col) == (2, 4)
    assert [item["header"] for item in report.sample_positions] == ["D01", "D02", "D03"]
    assert report.ion_positions["Na"]["row"] == 2
    assert report.ion_positions["Na"]["letter"] == "A"
    assert report.confidence_level == "高"
    assert report.needs_confirmation is False
    _json_safe(report.to_dict())


# =====================================================================
# D. 多层表头：分组行 + 字段行 + 单位行
# =====================================================================
def test_multi_header_with_group_row_and_unit_row(tmp_path):
    rows, merges = multi_header_rows()
    sheet, report = _detect(
        write_xlsx(tmp_path / "multi_header.xlsx", rows, merges=merges)
    )

    assert report.layout_type == "horizontal"
    assert report.header_rows == (1, 2)
    assert report.unit_row == 3
    assert (report.data_start_row, report.data_end_row) == (4, 6)
    assert report.units["Na"]["source"] == "unit_row"
    assert report.units["Na"]["text"] == "mg/L"
    assert report.confidence_level == "高"
    # 合并单元格"阳离子"展开后仍能参与判定，但原始网格不被改写
    assert sheet.cell(1, 2).value == "阳离子"
    assert sheet.cell(1, 3).value is None  # 合并区域非锚点，原值仍为空


# =====================================================================
# E. 不规则：中间空行 + 末尾汇总/备注
# =====================================================================
def test_irregular_table_skips_summary_and_notes(tmp_path):
    sheet, report = _detect(write_xlsx(tmp_path / "irregular.xlsx", irregular_rows()))

    assert (report.data_start_row, report.data_end_row) == (2, 4)
    assert 5 in report.summary_rows  # 平均值
    assert report.needs_confirmation is True
    assert any("非样品行" in note for note in report.notes)
    # 汇总行没有被算进数据区
    assert report.data_end_row < 5


def test_additional_table_block(tmp_path):
    rows = standard_rows() + [[], standard_rows()[0], ["E01", 70, 4, 40, 15, 200, 60, 55]]
    sheet, report = _detect(write_xlsx(tmp_path / "two_tables.xlsx", rows))

    assert report.data_end_row == 4  # 第一张表的数据只到第 4 行
    assert report.data_blocks, "应登记第二张表的位置"
    block = report.data_blocks[0]
    assert block["status"] == "additional_table_detected"
    assert block["header_row"] == 6
    assert report.needs_confirmation is True


# =====================================================================
# 未知 / 低置信度
# =====================================================================
def test_unknown_layout_for_non_hydro_sheet(tmp_path):
    rows = [["说明文字", "没有离子"], ["第一行", "第二行"], ["a", "b"]]
    sheet, report = _detect(write_xlsx(tmp_path / "unknown.xlsx", rows))

    assert report.layout_type == "unknown"
    assert report.candidates == ()
    assert report.needs_confirmation is True
    assert report.unrecognized_areas
    _json_safe(report.to_dict())


def test_low_confidence_without_sample_id(tmp_path):
    rows = [
        ["Na (mg/L)", "Ca (mg/L)", "Cl (mg/L)"],
        [100, 60, 90],
        [120, 55, 88],
    ]
    sheet, report = _detect(write_xlsx(tmp_path / "low.xlsx", rows))

    assert report.layout_type == "horizontal"
    assert report.confidence_level in ("中", "低")
    assert report.needs_confirmation is True
    assert any("样品编号" in note for note in report.notes)


def test_missing_units_are_reported_not_assumed(tmp_path):
    rows = [
        ["样品编号", "Na", "Ca", "Mg", "HCO3", "Cl", "SO4"],
        ["D01", 100, 60, 20, 300, 90, 80],
        ["D02", 120, 55, 22, 310, 88, 78],
    ]
    sheet, report = _detect(write_xlsx(tmp_path / "no_units.xlsx", rows))

    assert all(report.units[name]["source"] == "missing" for name in report.ion_positions)
    assert all(report.units[name]["text"] is None for name in report.ion_positions)


# =====================================================================
# 人工指定版面
# =====================================================================
def test_apply_manual_layout_overrides_detection(tmp_path):
    path = write_xlsx(tmp_path / "manual.xlsx", titled_rows())
    book = io_excel.read_workbook(path)
    sheet = book.sheets[0]

    report = layout_detect.apply_manual_layout(
        sheet,
        header_row=3,
        data_start_row=4,
        data_end_row=5,
        sample_id_column=1,
    )
    assert report.manual is True
    assert report.confidence_level == "人工"
    assert report.needs_confirmation is False
    assert report.header_rows == (3,)
    assert (report.data_start_row, report.data_end_row) == (4, 5)
    assert report.ion_positions["Na"]["column"] == 2
    assert report.ion_positions["Na"]["mapping_method"] == "manual"


def test_apply_manual_layout_validates_input(tmp_path):
    path = write_xlsx(tmp_path / "manual_bad.xlsx", standard_rows())
    book = io_excel.read_workbook(path)
    sheet = book.sheets[0]

    with pytest.raises(ValueError):
        layout_detect.apply_manual_layout(sheet, header_row=0, data_start_row=2)
    with pytest.raises(ValueError):
        layout_detect.apply_manual_layout(sheet, header_row=1, data_start_row=1)
    with pytest.raises(ValueError):
        layout_detect.apply_manual_layout(
            sheet, header_row=1, data_start_row=2, ion_columns={"Fe": 2}
        )
    with pytest.raises(ValueError):
        layout_detect.apply_manual_layout(
            sheet, header_row=1, data_start_row=2, ion_columns={"Na": 99}
        )


def test_detect_layout_rejects_non_sheet():
    with pytest.raises(TypeError):
        layout_detect.detect_layout({"name": "x"})