"""版面自动识别（阶段2a）。

目标：在"不知道表头在哪、数据从哪里开始"的前提下，识别水化学表的排列方式，
并**保留 Excel 原始行列位置**。只读不写：不修改任何单元格、不做清洗、不做单位换算。

支持的版面
----------
* A 标准横向：样品为行、离子为列。
* B 带标题/说明/空行：表头未必在第 1 行。
* C 纵向：离子为行、样品为列。
* D 多层表头：分组行（阳离子/阴离子）+ 字段行（+ 可能的单位行）。
* E 不规则：数据区中间有空行、末尾有"平均值/合计/备注"等非样品行、
  同一工作表里还有第二张表（只登记位置并标记，不强行二次解析）。

置信度
------
score ≥ 0.75 → 高；≥ 0.55 → 中；否则低。低置信度、无样品编号列、
候选方案分数接近（<0.05）时 ``needs_confirmation=True``，调用方不得继续自动处理。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

from column_mapper import (
    HEADER_FIELD_LABELS,
    ION_FIELDS,
    OPTIONAL_ION_FIELDS,
    extract_unit,
    identify_header,
)
from io_excel import SheetRecord, column_letter

__all__ = [
    "LayoutReport",
    "LayoutCandidate",
    "detect_layout",
    "apply_manual_layout",
    "SUMMARY_KEYWORDS",
]

SUMMARY_KEYWORDS = (
    "平均",
    "均值",
    "合计",
    "总计",
    "小计",
    "最大",
    "最小",
    "标准差",
    "方差",
    "统计",
    "备注",
    "说明",
    "注：",
    "注:",
    "average",
    "mean",
    "sum",
    "max",
    "min",
    "std",
)

GROUP_KEYWORDS = ("阳离子", "阴离子", "项目", "指标", "组分", "参数", "cation", "anion")

_LAYOUT_LABELS = {
    "horizontal": "横向（样品为行、离子为列）",
    "vertical": "纵向（离子为行、样品为列）",
    "unknown": "未识别",
}


@dataclass(frozen=True)
class LayoutCandidate:
    """一个候选版面（用于展示"为什么选它/为什么犹豫"）。"""

    layout_type: str
    score: float
    header_rows: tuple[int, ...] = ()
    header_columns: tuple[int, ...] = ()
    detail: str = ""

    def to_dict(self) -> dict:
        return {
            "layout_type": self.layout_type,
            "score": round(self.score, 4),
            "header_rows": list(self.header_rows),
            "header_columns": list(self.header_columns),
            "detail": self.detail,
        }


@dataclass
class LayoutReport:
    """一张工作表的版面识别结果。"""

    sheet_name: str
    layout_type: str = "unknown"
    layout_type_label: str = _LAYOUT_LABELS["unknown"]
    header_rows: tuple[int, ...] = ()
    header_columns: tuple[int, ...] = ()
    unit_row: Optional[int] = None
    unit_column: Optional[int] = None
    data_start_row: Optional[int] = None
    data_end_row: Optional[int] = None
    data_start_col: Optional[int] = None
    data_end_col: Optional[int] = None
    sample_axis: str = "unknown"
    sample_positions: tuple[dict, ...] = ()
    ion_positions: dict = field(default_factory=dict)
    field_positions: dict = field(default_factory=dict)
    units: dict = field(default_factory=dict)
    confidence: float = 0.0
    confidence_level: str = "低"
    evidence: tuple[str, ...] = ()
    candidates: tuple[LayoutCandidate, ...] = ()
    needs_confirmation: bool = True
    summary_rows: tuple[int, ...] = ()
    unrecognized_areas: tuple[dict, ...] = ()
    data_blocks: tuple[dict, ...] = ()
    notes: tuple[str, ...] = ()
    manual: bool = False

    @property
    def is_horizontal(self) -> bool:
        return self.layout_type == "horizontal"

    @property
    def is_vertical(self) -> bool:
        return self.layout_type == "vertical"

    def to_dict(self) -> dict:
        return {
            "sheet_name": self.sheet_name,
            "layout_type": self.layout_type,
            "layout_type_label": self.layout_type_label,
            "header_rows": list(self.header_rows),
            "header_columns": list(self.header_columns),
            "unit_row": self.unit_row,
            "unit_column": self.unit_column,
            "data_start_row": self.data_start_row,
            "data_end_row": self.data_end_row,
            "data_start_col": self.data_start_col,
            "data_end_col": self.data_end_col,
            "sample_axis": self.sample_axis,
            "sample_positions": list(self.sample_positions),
            "ion_positions": dict(self.ion_positions),
            "field_positions": dict(self.field_positions),
            "units": dict(self.units),
            "confidence": round(self.confidence, 4),
            "confidence_level": self.confidence_level,
            "evidence": list(self.evidence),
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "needs_confirmation": self.needs_confirmation,
            "summary_rows": list(self.summary_rows),
            "unrecognized_areas": list(self.unrecognized_areas),
            "data_blocks": list(self.data_blocks),
            "notes": list(self.notes),
            "manual": self.manual,
        }


# =====================================================================
# 内部网格包装（合并单元格按左上角值展开，不改原始数据）
# =====================================================================
class _Grid:
    def __init__(self, sheet: SheetRecord) -> None:
        self.sheet = sheet
        self.rows = sheet.max_row
        self.cols = sheet.max_column
        self._cells = sheet.expanded_grid()

    def cell(self, row: int, column: int):
        if row < 1 or column < 1 or row > self.rows or column > self.cols:
            return None
        return self._cells[row - 1][column - 1]

    def text(self, row: int, column: int) -> str:
        record = self.cell(row, column)
        return "" if record is None else (record.raw_text or "")

    def value(self, row: int, column: int):
        record = self.cell(row, column)
        return None if record is None else record.value

    def row_texts(self, row: int) -> list[str]:
        return [self.text(row, column) for column in range(1, self.cols + 1)]

    def is_blank_row(self, row: int) -> bool:
        return all(not text.strip() for text in self.row_texts(row))


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _preview(texts: Sequence[str], limit: int = 5) -> str:
    parts = [text.strip() for text in texts if text and text.strip()]
    return " | ".join(parts[:limit])


def _summary_like(texts: Sequence[str]) -> bool:
    head = " ".join(text.strip() for text in texts[:4] if text and text.strip()).lower()
    return any(keyword in head for keyword in SUMMARY_KEYWORDS)


def _blank_fraction(grid: _Grid, row: int) -> float:
    if grid.cols == 0:
        return 1.0
    blanks = sum(1 for text in grid.row_texts(row) if not text.strip())
    return blanks / grid.cols


def _field_matches(grid: _Grid, row: int) -> dict:
    """一行里每个标准字段第一次出现的位置。"""
    matches: dict = {}
    for column in range(1, grid.cols + 1):
        text = grid.text(row, column).strip()
        if not text:
            continue
        match = identify_header(text)
        if match.field and match.kind in ("ion", "property") and match.field not in matches:
            matches[match.field] = (column, match)
    return matches


def _ion_fields_in(matches: dict) -> list:
    return [name for name in matches if name in ION_FIELDS or name in OPTIONAL_ION_FIELDS]


def _looks_like_group_row(grid: _Grid, row: int, ion_columns: Sequence[int]) -> bool:
    if row < 1:
        return False
    texts = [grid.text(row, column).strip() for column in ion_columns]
    non_empty = [text for text in texts if text]
    if len(non_empty) < 2:
        return False
    joined = " ".join(non_empty).lower()
    return any(keyword in joined for keyword in GROUP_KEYWORDS)


def _numeric_density(grid: _Grid, start_row: int, ion_columns: Sequence[int], lookahead: int = 5) -> float:
    """数据起始行之后 lookahead 行的数字密度（表格末尾不足时按 0 计）。"""
    total = lookahead * len(ion_columns)
    if total == 0:
        return 0.0
    numeric = 0
    for row in range(start_row, min(start_row + lookahead, grid.rows + 1)):
        for column in ion_columns:
            if _is_number(grid.value(row, column)):
                numeric += 1
    return numeric / total


def _header_units(grid: _Grid, header_row: int, matches: dict) -> dict:
    """从表头文本里抽单位（field → UnitMatch|None）。"""
    units = {}
    for field_name, (column, _match) in matches.items():
        units[field_name] = extract_unit(grid.text(header_row, column))
    return units


def _unit_row_for(grid: _Grid, row: int, matches: dict) -> Optional[int]:
    """判断 row 是否是单位行：≥2 个表头列命中单位，且该行几乎不是字段行。"""
    if row > grid.rows:
        return None
    hit_columns = 0
    for field_name, (column, _match) in matches.items():
        if extract_unit(grid.text(row, column)) is not None:
            hit_columns += 1
    if hit_columns < 2:
        return None
    # 如果该行本身又出现 ≥2 个离子字段，它是第二层表头而不是单位行
    if len(_ion_fields_in(_field_matches(grid, row))) >= 2:
        return None
    return row


def _locate_field(grid: _Grid, header_rows: Sequence[int], field_name: str):
    """在多层表头里找到某字段真正的单元格（返回 row, column, match）。"""
    for row in header_rows:
        for column in range(1, grid.cols + 1):
            text = grid.text(row, column).strip()
            if not text:
                continue
            match = identify_header(text)
            if match.field == field_name:
                return row, column, match
    return None


def _unit_for_field(
    grid: _Grid, header_rows: Sequence[int], unit_row: Optional[int], column: int
):
    """在多层表头与单位行里找单位，返回 (UnitMatch|None, source)。"""
    for row in header_rows:
        unit_match = extract_unit(grid.text(row, column))
        if unit_match is not None:
            return unit_match, "header"
    if unit_row is not None:
        unit_match = extract_unit(grid.text(unit_row, column))
        if unit_match is not None:
            return unit_match, "unit_row"
    return None, "missing"


# =====================================================================
# 候选扫描
# =====================================================================
def _horizontal_candidates(grid: _Grid, max_scan: int) -> list[dict]:
    candidates = []
    for row in range(1, min(max_scan, grid.rows) + 1):
        if grid.is_blank_row(row):
            continue
        matches = _field_matches(grid, row)
        ions = _ion_fields_in(matches)
        if len(ions) < 3:
            continue
        ion_columns = [matches[name][0] for name in ions]

        header_rows: list[int] = []
        if _looks_like_group_row(grid, row - 1, ion_columns):
            header_rows.append(row - 1)
        header_rows.append(row)

        # 第二层字段行（同一离子重复出现或出现新的离子字段）
        second_header = None
        second_matches = _field_matches(grid, row + 1)
        if len(_ion_fields_in(second_matches)) >= 2:
            second_header = row + 1
            header_rows.append(second_header)

        unit_row = _unit_row_for(grid, (second_header or row) + 1, matches)
        data_start = (unit_row or header_rows[-1]) + 1

        # 样品编号可能写在分组行上（如 A1="样品编号"、B1:E1 合并"阳离子"）
        combined = dict(matches)
        for header_row in header_rows:
            if header_row == row:
                continue
            for name, (column, match) in _field_matches(grid, header_row).items():
                combined.setdefault(name, (column, match))

        has_sample = "sample_id" in combined
        unit_hits = sum(
            1
            for name in ions
            if extract_unit(grid.text(row, matches[name][0])) is not None
            or (unit_row is not None and extract_unit(grid.text(unit_row, matches[name][0])) is not None)
        )
        density = _numeric_density(grid, data_start, ion_columns)
        score = (
            0.40 * min(len(ions) / 6, 1.0)
            + 0.20 * (1.0 if has_sample else 0.0)
            + 0.25 * density
            + 0.10 * min(unit_hits / 3, 1.0)
            + 0.05 * (1.0 - _blank_fraction(grid, row))
        )
        candidates.append(
            {
                "layout_type": "horizontal",
                "score": score,
                "header_rows": tuple(header_rows),
                "unit_row": unit_row,
                "data_start": data_start,
                "matches": matches,
                "ions": ions,
                "density": density,
                "detail": (
                    f"第 {row} 行识别到 {len(ions)} 个离子字段"
                    + ("，含样品编号" if has_sample else "，未识别到样品编号")
                    + (f"，单位行第 {unit_row} 行" if unit_row else "")
                ),
            }
        )
    return candidates


def _vertical_sample_row(grid: _Grid, ion_column: int, first_ion_row: int) -> Optional[int]:
    best = None
    for row in range(1, first_ion_row):
        labels = [
            grid.text(row, column).strip()
            for column in range(ion_column + 1, grid.cols + 1)
            if grid.text(row, column).strip()
        ]
        if len(labels) < 2:
            continue
        corner = grid.text(row, ion_column).strip()
        corner_match = identify_header(corner) if corner else None
        looks_like_sample_row = (
            (corner_match is not None and corner_match.kind == "property")
            or any(keyword in corner for keyword in ("离子", "项目", "指标", "参数", "组分"))
            or not corner
        )
        if looks_like_sample_row:
            best = row
    return best


def _vertical_candidates(grid: _Grid, max_scan: int) -> list[dict]:
    candidates = []
    for column in range(1, min(6, grid.cols) + 1):
        ion_rows: dict = {}
        for row in range(1, min(max_scan, grid.rows) + 1):
            text = grid.text(row, column).strip()
            if not text:
                continue
            match = identify_header(text)
            if match.field in ION_FIELDS or match.field in OPTIONAL_ION_FIELDS:
                if match.field not in ion_rows:
                    ion_rows[match.field] = (row, match)
        if len(ion_rows) < 3:
            continue
        rows = sorted(row for row, _ in ion_rows.values())
        contiguity = len(rows) / (rows[-1] - rows[0] + 1)
        sample_row = _vertical_sample_row(grid, column, rows[0])
        score = (
            0.50 * min(len(ion_rows) / 6, 1.0)
            + 0.20 * (1.0 if sample_row else 0.0)
            + 0.20 * contiguity
            + 0.10 * (1.0 if sample_row and grid.text(sample_row, column).strip() else 0.0)
        )
        candidates.append(
            {
                "layout_type": "vertical",
                "score": score,
                "ion_column": column,
                "ion_rows": ion_rows,
                "rows": rows,
                "sample_row": sample_row,
                "header_rows": (sample_row,) if sample_row else (),
                "detail": (
                    f"第 {column} 列识别到 {len(ion_rows)} 个离子字段"
                    + (f"，样品行第 {sample_row} 行" if sample_row else "，未识别到样品编号行")
                ),
            }
        )
    return candidates


# =====================================================================
# 数据区扫描
# =====================================================================
def _scan_horizontal_block(grid: _Grid, start_row: int, ion_columns: Sequence[int], matches: dict):
    """返回 (data_end, summary_rows, unrecognized_rows, extra_header_rows)。"""
    data_end = None
    summary_rows: list[int] = []
    unrecognized: list[dict] = []
    extra_headers: list[int] = []
    for row in range(start_row, grid.rows + 1):
        texts = grid.row_texts(row)
        if all(not text.strip() for text in texts):
            continue
        if _summary_like(texts):
            summary_rows.append(row)
            continue
        if data_end is not None and len(_ion_fields_in(_field_matches(grid, row))) >= 2:
            extra_headers.append(row)
            break
        numeric_hits = sum(1 for column in ion_columns if _is_number(grid.value(row, column)))
        if numeric_hits >= 1:
            data_end = row
        else:
            unrecognized.append(
                {"row": row, "reason": "数据区内非数值行（未当作样品行）", "preview": _preview(texts)}
            )
    return data_end, summary_rows, unrecognized, extra_headers


def _scan_vertical_block(grid: _Grid, ion_rows: Sequence[int], first_col: int):
    data_end_col = None
    for column in range(first_col, grid.cols + 1):
        for row in ion_rows:
            if _is_number(grid.value(row, column)):
                data_end_col = column
                break
    return data_end_col


# =====================================================================
# 主入口
# =====================================================================
def detect_layout(sheet: SheetRecord, *, max_header_scan: int = 60) -> LayoutReport:
    """识别一张工作表的版面；无法可靠判断时返回低置信度 + 候选，不硬选。"""
    if not isinstance(sheet, SheetRecord):
        raise TypeError(f"detect_layout 需要 SheetRecord，收到 {type(sheet).__name__}")

    report = LayoutReport(sheet_name=sheet.name)
    if sheet.is_empty:
        report.notes = ("空工作表：没有可识别的数据",)
        report.needs_confirmation = True
        return report

    grid = _Grid(sheet)
    horizontal = _horizontal_candidates(grid, max_header_scan)
    vertical = _vertical_candidates(grid, max_header_scan)
    all_candidates = sorted(horizontal + vertical, key=lambda item: item["score"], reverse=True)
    report.candidates = tuple(
        LayoutCandidate(
            layout_type=item["layout_type"],
            score=item["score"],
            header_rows=item.get("header_rows", ()),
            header_columns=(item["ion_column"],) if item["layout_type"] == "vertical" else (),
            detail=item["detail"],
        )
        for item in all_candidates[:3]
    )

    if not all_candidates:
        report.notes = (
            "未找到任何包含 ≥3 个离子字段的行/列：可能不是水化学数据表，或离子名称无法识别",
        )
        report.unrecognized_areas = tuple(
            {"row": row, "reason": "未参与识别的非空行", "preview": _preview(grid.row_texts(row))}
            for row in range(1, grid.rows + 1)
            if not grid.is_blank_row(row)
        )
        return report

    best = all_candidates[0]
    second = all_candidates[1] if len(all_candidates) > 1 else None
    ambiguous = bool(second and (best["score"] - second["score"]) < 0.05)

    if best["layout_type"] == "horizontal":
        matches = best["matches"]
        ions = best["ions"]
        ion_columns = [matches[name][0] for name in ions]
        sample_location = _locate_field(grid, best["header_rows"], "sample_id")
        sample_column = sample_location[1] if sample_location else None
        data_start_col = min([sample_column] + ion_columns) if sample_column else min(ion_columns)
        data_end_col = max(ion_columns)

        data_end, summary_rows, unrecognized, extra_headers = _scan_horizontal_block(
            grid, best["data_start"], ion_columns, matches
        )
        report.layout_type = "horizontal"
        report.layout_type_label = _LAYOUT_LABELS["horizontal"]
        report.header_rows = best["header_rows"]
        report.unit_row = best["unit_row"]
        report.data_start_row = best["data_start"]
        report.data_end_row = data_end
        report.data_start_col = data_start_col
        report.data_end_col = data_end_col
        report.sample_axis = "row"
        if sample_column:
            sample_header_row = sample_location[0]
            report.sample_positions = (
                {
                    "row": sample_header_row,
                    "column": sample_column,
                    "letter": column_letter(sample_column),
                    "header": grid.text(sample_header_row, sample_column),
                },
            )
        for name in ions:
            located = _locate_field(grid, best["header_rows"], name)
            if located is not None:
                header_row_for_field, column, match = located
            else:  # pragma: no cover - 理论上不会发生
                header_row_for_field = best["header_rows"][-1]
                column, match = matches[name]
            unit_match, unit_source = _unit_for_field(
                grid, best["header_rows"], best["unit_row"], column
            )
            report.ion_positions[name] = {
                "row": header_row_for_field,
                "column": column,
                "letter": column_letter(column),
                "header_text": grid.text(header_row_for_field, column) or match.original,
                "mapping_method": match.method,
                "confidence": match.confidence,
            }
            report.units[name] = {
                "text": unit_match.text if unit_match else None,
                "unit": unit_match.canonical if unit_match else None,
                "supported": unit_match.supported if unit_match else None,
                "source": unit_source,
            }
        for name, (column, match) in matches.items():
            if name in ions:
                continue
            report.field_positions[name] = {
                "row": best["header_rows"][-1],
                "column": column,
                "letter": column_letter(column),
                "header_text": match.original,
            }
        report.evidence = (
            f"第 {best['header_rows'][-1]} 行有 {len(ions)} 个离子字段，"
            f"数据区数字密度 {best['density']:.2f}",
            "样品编号列：" + (column_letter(sample_column) if sample_column else "未识别"),
            "表头行：" + "、".join(str(row) for row in best["header_rows"]),
        )
        report.summary_rows = tuple(summary_rows)
        report.unrecognized_areas = tuple(unrecognized)
        if extra_headers:
            report.data_blocks = tuple(
                {
                    "header_row": row,
                    "status": "additional_table_detected",
                    "note": "主数据区之后又出现疑似表头：可能是同表第二张表，需人工确认后再处理",
                }
                for row in extra_headers
            )
        if data_end is None:
            report.notes += ("识别到表头但数据区没有数值行，请人工确认",)
    else:
        ion_column = best["ion_column"]
        ion_rows = best["ion_rows"]
        rows = best["rows"]
        sample_row = best["sample_row"]
        data_end_col = _scan_vertical_block(grid, rows, ion_column + 1)
        report.layout_type = "vertical"
        report.layout_type_label = _LAYOUT_LABELS["vertical"]
        report.header_rows = best["header_rows"]
        report.header_columns = (ion_column,)
        report.data_start_row = rows[0]
        report.data_end_row = rows[-1]
        report.data_start_col = ion_column + 1
        report.data_end_col = data_end_col
        report.sample_axis = "column"
        if sample_row:
            report.sample_positions = tuple(
                {
                    "column": column,
                    "letter": column_letter(column),
                    "header": grid.text(sample_row, column),
                }
                for column in range(ion_column + 1, (data_end_col or grid.cols) + 1)
                if grid.text(sample_row, column).strip()
            )
        for name, (row, match) in ion_rows.items():
            unit_match = extract_unit(match.original)
            report.ion_positions[name] = {
                "row": row,
                "column": ion_column,
                "letter": column_letter(ion_column),
                "header_text": match.original,
                "mapping_method": match.method,
                "confidence": match.confidence,
            }
            report.units[name] = {
                "text": unit_match.text if unit_match else None,
                "unit": unit_match.canonical if unit_match else None,
                "supported": unit_match.supported if unit_match else None,
                "source": "header" if unit_match else "missing",
            }
        report.evidence = (
            f"第 {ion_column} 列有 {len(ion_rows)} 个离子字段（纵向排列）",
            "样品行：" + (str(sample_row) if sample_row else "未识别"),
        )
        report.notes += ("纵向版面：每个样品一列，数据行为离子",)

    # 表头上方的标题/说明行也登记为未识别区域（不当作样品行，也不静默丢弃）
    if report.header_rows:
        above = tuple(
            {
                "row": row,
                "reason": "表头上方的标题/说明行（未参与识别）",
                "preview": _preview(grid.row_texts(row)),
            }
            for row in range(1, report.header_rows[0])
            if not grid.is_blank_row(row)
        )
        if above:
            report.unrecognized_areas = above + tuple(report.unrecognized_areas)

    report.confidence = float(best["score"])
    if report.confidence >= 0.75:
        report.confidence_level = "高"
    elif report.confidence >= 0.55:
        report.confidence_level = "中"
    else:
        report.confidence_level = "低"

    reasons = []
    if report.confidence_level != "高":
        reasons.append(f"置信度{report.confidence_level}（{report.confidence:.2f}）")
    if not report.sample_positions:
        reasons.append("未识别到样品编号位置")
    if ambiguous and second is not None:
        reasons.append(
            f"两个候选方案分数接近（{best['score']:.2f} vs {second['score']:.2f}），"
            f"另一候选为{_LAYOUT_LABELS[second['layout_type']]}"
        )
    if report.data_end_row is None:
        reasons.append("数据区为空")
    if report.summary_rows:
        reasons.append(
            f"检测到 {len(report.summary_rows)} 行疑似非样品行（已从数据区排除），请确认"
        )
    if report.data_blocks:
        reasons.append("主数据区之后还检测到疑似第二张表，需人工确认后再处理")
    if reasons:
        report.needs_confirmation = True
        report.notes = tuple(report.notes) + tuple(reasons)
    else:
        report.needs_confirmation = False

    return report


def apply_manual_layout(
    sheet: SheetRecord,
    *,
    header_row: int,
    data_start_row: int,
    data_end_row: Optional[int] = None,
    ion_columns: Optional[dict] = None,
    sample_id_column: Optional[int] = None,
    unit_row: Optional[int] = None,
) -> LayoutReport:
    """人工指定版面（用于修正自动识别），返回 ``manual=True`` 的报告。

    Parameters
    ----------
    header_row : int
        表头所在行（1 起）。
    data_start_row, data_end_row : int
        数据区行范围；``data_end_row=None`` 时扫描到最后一个数值行。
    ion_columns : dict | None
        ``{标准字段: 列号}`` 覆盖自动识别结果。
    sample_id_column : int | None
        样品编号列（1 起）；``None`` 时按表头自动找。
    unit_row : int | None
        单位行；``None`` 时尝试表头下一行。
    """
    if not isinstance(sheet, SheetRecord):
        raise TypeError(f"apply_manual_layout 需要 SheetRecord，收到 {type(sheet).__name__}")
    if header_row < 1 or data_start_row <= header_row:
        raise ValueError("header_row 必须 ≥1，且 data_start_row 必须大于 header_row")

    grid = _Grid(sheet)
    matches = _field_matches(grid, header_row)
    if ion_columns:
        resolved = {}
        for name, column in ion_columns.items():
            if name not in ION_FIELDS and name not in OPTIONAL_ION_FIELDS:
                raise ValueError(f"ion_columns 含未知标准字段 {name!r}")
            if column < 1 or column > grid.cols:
                raise ValueError(f"{name} 的列号 {column} 超出范围 1..{grid.cols}")
            resolved[name] = column
    else:
        resolved = {name: matches[name][0] for name in _ion_fields_in(matches)}
    if len(resolved) < 1:
        raise ValueError("人工版面至少需要指定 1 个离子列")

    if sample_id_column is None and "sample_id" in matches:
        sample_id_column = matches["sample_id"][0]
    ion_columns_sorted = sorted(resolved.values())
    if data_end_row is None:
        data_end_row = data_start_row - 1
        for row in range(data_start_row, grid.rows + 1):
            if any(_is_number(grid.value(row, column)) for column in ion_columns_sorted):
                data_end_row = row
    if unit_row is None:
        unit_row = _unit_row_for(grid, header_row + 1, matches)

    report = LayoutReport(
        sheet_name=sheet.name,
        layout_type="horizontal",
        layout_type_label=_LAYOUT_LABELS["horizontal"],
        header_rows=(header_row,),
        unit_row=unit_row,
        data_start_row=data_start_row,
        data_end_row=data_end_row if data_end_row >= data_start_row else None,
        data_start_col=min(ion_columns_sorted + ([sample_id_column] if sample_id_column else [])),
        data_end_col=max(ion_columns_sorted),
        sample_axis="row",
        confidence=1.0,
        confidence_level="人工",
        needs_confirmation=False,
        manual=True,
        evidence=("人工指定版面：header_row=%d, data=%d..%s" % (header_row, data_start_row, data_end_row),),
    )
    if sample_id_column:
        report.sample_positions = (
            {
                "column": sample_id_column,
                "letter": column_letter(sample_id_column),
                "header": grid.text(header_row, sample_id_column),
            },
        )
    for name, column in resolved.items():
        match = identify_header(grid.text(header_row, column))
        unit_match = extract_unit(grid.text(header_row, column))
        source = "header" if unit_match else "missing"
        if unit_match is None and unit_row:
            unit_match = extract_unit(grid.text(unit_row, column))
            source = "unit_row" if unit_match else "missing"
        report.ion_positions[name] = {
            "row": header_row,
            "column": column,
            "letter": column_letter(column),
            "header_text": match.original,
            "mapping_method": "manual",
            "confidence": "manual",
        }
        report.units[name] = {
            "text": unit_match.text if unit_match else None,
            "unit": unit_match.canonical if unit_match else None,
            "supported": unit_match.supported if unit_match else None,
            "source": source,
        }
    return report