"""测试用 Excel 夹具：全部是**真实文件**，不使用 mock。

放在 ``tests/`` 下、文件名以下划线开头，pytest 不会把它当测试收集。
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

from openpyxl import Workbook

__all__ = [
    "write_xlsx",
    "write_xls",
    "make_no_sheet_workbook",
    "write_corrupt_file",
    "standard_rows",
    "titled_rows",
    "multi_header_rows",
    "vertical_rows",
    "irregular_rows",
]


def _fill(ws, rows) -> None:
    for row_index, row in enumerate(rows, start=1):
        for column_index, value in enumerate(row, start=1):
            if value is None:
                continue
            ws.cell(row=row_index, column=column_index, value=value)


def write_xlsx(
    path: Path,
    rows,
    *,
    sheet_name: str = "Sheet1",
    merges=(),
    extra_sheets=None,
) -> Path:
    """把 ``rows`` 写成真实 .xlsx；``None`` 表示跳过该单元格。"""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_name
    _fill(sheet, rows)
    for merged in merges:
        sheet.merge_cells(merged)
    for name, extra_rows in (extra_sheets or {}).items():
        extra = workbook.create_sheet(name)
        _fill(extra, extra_rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    return path


def write_xls(path: Path, rows, *, sheet_name: str = "Sheet1") -> Path:
    """把 ``rows`` 写成真实 .xls（需要 xlwt；仅供测试生成夹具）。"""
    try:
        import xlwt
    except ImportError as exc:  # pragma: no cover - 依赖缺失时由测试 skip
        raise RuntimeError("生成 .xls 夹具需要 xlwt（pip install xlwt）") from exc
    workbook = xlwt.Workbook()
    sheet = workbook.add_sheet(sheet_name)
    for row_index, row in enumerate(rows):
        for column_index, value in enumerate(row):
            if value is None:
                continue
            sheet.write(row_index, column_index, value)
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(str(path))
    return path


def make_no_sheet_workbook(path: Path) -> Path:
    """构造"零工作表"的 .xlsx（真实 Excel 不允许，但文件结构可以存在）。

    openpyxl 无法直接保存零工作表，这里把 ``xl/workbook.xml`` 的 ``<sheets>`` 清空。
    """
    base = path.with_name(path.stem + "_base.xlsx")
    workbook = Workbook()
    workbook.active["A1"] = "x"
    workbook.save(base)

    with zipfile.ZipFile(base) as source, zipfile.ZipFile(
        path, "w", zipfile.ZIP_DEFLATED
    ) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/workbook.xml":
                text = data.decode("utf-8")
                text = re.sub(r"<sheets>.*?</sheets>", "<sheets/>", text, flags=re.S)
                data = text.encode("utf-8")
            target.writestr(item, data)
    base.unlink(missing_ok=True)
    return path


def write_corrupt_file(path: Path, content: bytes = b"this is not an excel file") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


# =====================================================================
# 常用版面
# =====================================================================
def standard_rows():
    """标准横向：第 1 行表头（带单位），3 个样品。"""
    return [
        ["样品编号", "Na⁺ (mg/L)", "K⁺ (mg/L)", "Ca²⁺ (mg/L)", "Mg²⁺ (mg/L)",
         "HCO3⁻ (mg/L)", "Cl⁻ (mg/L)", "SO4²⁻ (mg/L)"],
        ["D01", 100, 5, 60, 20, 300, 90, 80],
        ["D02", 120, 6, 55, 22, 310, 88, 78],
        ["D03", 110, 5.5, 58, 21, 305, 89, 79],
    ]


def titled_rows():
    """带标题与空行：表头在第 3 行。"""
    return [
        ["皇甫川流域 2025 年地下水水化学数据"],
        [],
        ["样品编号", "Na⁺ (mg/L)", "Ca²⁺ (mg/L)", "Mg²⁺ (mg/L)",
         "HCO3⁻ (mg/L)", "Cl⁻ (mg/L)", "SO4²⁻ (mg/L)"],
        ["D01", 100, 60, 20, 300, 90, 80],
        ["D02", 120, 55, 22, 310, 88, 78],
    ]


def multi_header_rows():
    """多层表头：分组行（合并）+ 字段行 + 单位行；返回 (rows, merges)。"""
    rows = [
        ["样品编号", "阳离子", None, None, None, "阴离子", None, None],
        [None, "Na⁺", "K⁺", "Ca²⁺", "Mg²⁺", "HCO3⁻", "Cl⁻", "SO4²⁻"],
        [None, "mg/L", "mg/L", "mg/L", "mg/L", "mg/L", "mg/L", "mg/L"],
        ["D01", 100, 5, 60, 20, 300, 90, 80],
        ["D02", 120, 6, 55, 22, 310, 88, 78],
        ["D03", 110, 5.5, 58, 21, 305, 89, 79],
    ]
    merges = ("B1:E1", "F1:H1")
    return rows, merges


def vertical_rows():
    """纵向：离子为行、样品为列（D01/D02/D03）。"""
    rows = [
        ["项目", "D01", "D02", "D03"],
        ["Na⁺", 100, 120, 110],
        ["K⁺", 5, 6, 5.5],
        ["Ca²⁺", 60, 55, 58],
        ["Mg²⁺", 20, 22, 21],
        ["HCO3⁻", 300, 310, 305],
        ["Cl⁻", 90, 88, 89],
        ["SO4²⁻", 80, 78, 79],
    ]
    return rows


def irregular_rows():
    """不规则：数据中间有空行、末尾有平均值与备注行，右侧有旁注。"""
    return [
        ["样品编号", "Na⁺ (mg/L)", "Ca²⁺ (mg/L)", "Mg²⁺ (mg/L)",
         "HCO3⁻ (mg/L)", "Cl⁻ (mg/L)", "SO4²⁻ (mg/L)", "备注"],
        ["D01", 100, 60, 20, 300, 90, 80, "正常"],
        [],
        ["D02", 120, 55, 22, 310, 88, 78, "正常"],
        ["平均值", 110, 57.5, 21, 305, 89, 79, "统计行"],
        ["备注：D02 为复测样品", None, None, None, None, None, None, None],
    ]