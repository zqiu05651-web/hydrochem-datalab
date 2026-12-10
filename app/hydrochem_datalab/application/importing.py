"""Read-only import proposals. Suggestions never become selections or concentrations."""
from __future__ import annotations

from datetime import date, datetime, time
import math
from statistics import median
from collections import Counter

from column_mapper import map_headers, extract_unit
from core.constants import IONS, CONSTANTS_VERSION
from io_excel import read_workbook, column_letter
from layout_detect import detect_layout

from .errors import ValidationError
from .storage import canonical_bytes, digest_bytes

FIELDS = tuple(IONS) + ("TDS", "pH", "EC", "TEMP")
REFERENCE_HEADERS = ("计算TDS", "阳离子", "阴离子", "误差")
RATIO_REL_TOL = 0.03
RATIO_MIN_PAIRS = 3
RATIO_MIN_FRACTION = 0.8


def json_value(value):
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float:
        return value if math.isfinite(value) else {"type": "nonfinite", "text": str(value)}
    if isinstance(value, (date, datetime, time)):
        return {"type": type(value).__name__, "text": value.isoformat()}
    raise ValidationError("读取到不能无损保存的单元格类型，请核对源文件")


def read_snapshot(path, sheet_name, *, filename):
    book = read_workbook(path)
    sheet = book.sheet(sheet_name)
    if sheet.is_empty:
        raise ValidationError("工作表为空；请选择含表头和样品的工作表")
    merged = {}
    for area in sheet.merged_ranges:
        anchor = column_letter(area["min_col"]) + str(area["min_row"])
        for row in range(area["min_row"], min(area["max_row"],sheet.max_row)+1):
            for col in range(area["min_col"], min(area["max_col"],sheet.max_column)+1):
                merged[row,col] = anchor
    return {
        "schema": 1, "file_sha256": book.sha256, "filename": filename,
        "sheet": sheet.name, "max_row": sheet.max_row, "max_column": sheet.max_column,
        "automatic_layout": detect_layout(sheet).to_dict(),
        "formulas_available": sheet.formulas_available,
        "merges_available": book.extension != ".xls",
        "merged_ranges": list(sheet.merged_ranges),
        "format_notice": "软件不读取底色/字体颜色，无法自动检测格式标记；如有含义请自行记录。",
        "cells": [[{
            "address": cell.address, "raw_text": cell.raw_text,
            "value": json_value(cell.value), "data_type": cell.data_type,
            "is_formula": cell.is_formula if sheet.formulas_available else None,
            "formula": cell.formula, "cached_value": json_value(cell.cached_value),
            "is_merged": (cell.row,cell.column) in merged if book.extension != ".xls" else None,
            "merged_anchor": merged.get((cell.row,cell.column)),
        } for cell in row] for row in sheet.grid],
    }


def _integer(value, label, maximum, minimum=1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValidationError(f"{label}必须在 {minimum}..{maximum} 范围内")
    return value


def _present(cell):
    return bool(cell["raw_text"].strip())


def _number(cell):
    value = cell["cached_value"] if cell["is_formula"] else cell["value"]
    # No parsing BDL, strings, missing, or negative values for a unit hypothesis.
    return value if type(value) in (int, float) and math.isfinite(value) and value > 0 else None


def ratio_suggestions(snapshot, field, columns, sample_rows):
    if field not in IONS:
        return []
    ion = IONS[field]
    factor = ion.charge / ion.molar_mass
    suggestions = []
    for mass_col in columns:
        for eq_col in columns:
            if mass_col == eq_col:
                continue
            ratios = []
            for row in sample_rows:
                a, b = (_number(snapshot["cells"][row - 1][col - 1]) for col in (mass_col, eq_col))
                if a is not None and b is not None:
                    ratios.append(b / a)
            fraction = (sum(math.isclose(v, factor, rel_tol=RATIO_REL_TOL) for v in ratios) / len(ratios)
                        if ratios else 0)
            if len(ratios) >= RATIO_MIN_PAIRS and fraction >= RATIO_MIN_FRACTION:
                suggestions.append({"possible_mass_column": mass_col, "possible_meq_column": eq_col,
                    "pairs": len(ratios), "median_ratio": median(ratios), "expected_ratio": factor,
                    "relative_tolerance": RATIO_REL_TOL, "matching_fraction": fraction,
                    "required_fraction": RATIO_MIN_FRACTION, "minimum_pairs": RATIO_MIN_PAIRS,
                    "charge": ion.charge, "molar_mass": ion.molar_mass,
                    "constants_version": CONSTANTS_VERSION,
                    "message": "比值接近 |z|/M，疑似 meq/L；仅为提示，必须逐组明确选择，不证明实际单位。"})
    return suggestions


def propose(snapshot, settings, *, column_fields=None):
    """No hidden fallback to numeric density: rows follow the chosen sample column."""
    if not isinstance(settings, dict):
        raise ValidationError("请明确指定表头、数据范围和样品列")
    rows, cols = snapshot["max_row"], snapshot["max_column"]
    header = _integer(settings.get("header_row"), "表头行", rows)
    start = _integer(settings.get("data_start_row"), "数据起始行", rows)
    end = _integer(settings.get("data_end_row"), "数据结束行", rows)
    if not header < start <= end:
        raise ValidationError("需指定横向版面：表头在数据范围之前；纵向表请先在副本中整理为每行一个样品")
    sample = settings.get("sample_column")
    if sample is not None:
        _integer(sample, "样品列", cols)
    unit_row = settings.get("unit_row")
    if unit_row is not None:
        _integer(unit_row, "单位行", rows)
        if unit_row == header or start <= unit_row <= end:
            raise ValidationError("单位行不得与表头或样品范围重叠；无单位行请选择无")
    headers = [cell["raw_text"] for cell in snapshot["cells"][header - 1]]
    units = [cell["raw_text"] for cell in snapshot["cells"][unit_row - 1]] if unit_row else None
    mapping = map_headers(headers, units=units)
    if column_fields is None:
        fields = {str(c): item.field if item.field in FIELDS else None
                  for c, item in enumerate(mapping.items, 1)}
    else:
        if not isinstance(column_fields, dict) or set(column_fields) != {str(c) for c in range(1, cols+1)}:
            raise ValidationError("人工映射必须逐列保留，包括所有参考列")
        fields = dict(column_fields)
        if any(v is not None and v not in FIELDS for v in fields.values()):
            raise ValidationError("映射含未知标准字段；不能解析时请保留参考并说明")
    if sample is not None:
        fields[str(sample)] = None
    original_groups = {}
    for col, match in enumerate(mapping.items, 1):
        if match.field in FIELDS:
            original_groups.setdefault(match.field, []).append(col)
    for field, positions in original_groups.items():
        if len(positions) > 1 and any(fields[str(col)] != field for col in positions):
            raise ValidationError("原识别冲突必须在冲突组逐项选择，不能通过改单列映射或样品列绕过")
    if any(headers[int(c)-1] in REFERENCE_HEADERS and field is not None for c, field in fields.items()):
        raise ValidationError("计算TDS、阳离子、阴离子及误差仅作用户参考，不得映射为输入列")
    columns = []
    grouped = {}
    for col, match in enumerate(mapping.items, 1):
        field = fields[str(col)]
        if field:
            grouped.setdefault(field, []).append(col)
        # Property units also need explicit extraction; frozen map_headers handles ion units only.
        unit = extract_unit(units[col-1]) if units and units[col-1].strip() else extract_unit(headers[col-1])
        columns.append({"column": col, "letter": column_letter(col), "header": headers[col-1],
            "field": field, "raw_unit": unit.text if unit else None,
            "unit_source": "unit_row" if units and units[col-1].strip() else "header" if unit else "missing",
            "detected_unit": unit.canonical if unit else None, "frozen_match": match.to_dict(),
            "reference_note": "误差为小数形式；原值不换算、不覆盖" if headers[col-1] == "误差" else "用户参考列；原样保留"})
    excluded, included, suspects = [], [], []
    for row in range(1, rows+1):
        if row in (header, unit_row):
            continue
        cells = snapshot["cells"][row-1]
        sample_cell = cells[sample-1] if sample else None
        summary = any(word in (sample_cell["raw_text"] if sample_cell else "") for word in ("平均", "合计", "总计", "标准限值"))
        if not start <= row <= end:
            reason = "数据范围之外；保留原始行"
        elif not any(_present(c) for c in cells):
            reason = "空白或仅空格行；保留原始行"
        elif sample_cell is None or not _present(sample_cell):
            reason = "疑似非样品行：样品编号为空"
        elif summary:
            reason = "疑似汇总/平均值行；需确认"
            suspects.append(row)
        else:
            included.append(row)
            continue
        excluded.append({"row": row, "reason": reason,
                         "values": [c["value"] for c in cells]})
    conflicts = [{"field": field, "columns": cols_,
                  "suggestions": ratio_suggestions(snapshot, field, cols_, included)}
                 for field, cols_ in grouped.items() if len(cols_) > 1]
    blockers = []
    if sample is None:
        blockers.append("请手动指定样品列；非空样品编号用于确定样品行")
    if not included:
        blockers.append("当前样品范围为空；请核对表头行、数据范围、样品列。若原表为纵向，先在副本中整理为每行一个样品")
    if not any(field in IONS for field in fields.values()):
        blockers.append("未映射离子列；请手动指定标准离子，无法确定的保留参考并核查原表")
    if sample and any(snapshot["cells"][row-1][sample-1]["is_formula"] or
                      snapshot["cells"][row-1][sample-1]["is_merged"] for row in included):
        blockers.append("样品编号含公式或合并单元格；请在源文件副本提供逐行明确的样品编号后重新导入")
    result = {"settings": dict(settings), "column_fields": fields, "columns": columns,
        "frozen_mapping": mapping.to_dict(), "conflicts": conflicts, "included_rows": included,
        "excluded_rows": excluded, "suspected_summary_rows": suspects, "blockers": blockers,
        "warnings": (["该.xls读取器不暴露公式与合并结构，无法确认是否合并；请人工核对样品列逐行编号、汇总行，必要时将副本另存为.xlsx后重新导入。本批仅保存映射，不放行正式计算。"]
                     if not snapshot["merges_available"] else []),
        "status": "awaiting_confirmation", "format_notice": (
            "用户报告：检测到格式标记(底色/字体颜色)，软件不使用，如有含义请自行记录。程序未检查颜色。"
            if settings.get("format_marks_reported") is True else snapshot["format_notice"]),
        "formula_notice": "公式文本不可用，不能判断是否为公式；合并结构待确认" if not snapshot["formulas_available"] else "原始公式与缓存单独保留，不计算公式",
        "all_units_missing": all(not c["raw_unit"] for c in columns if c["field"] in (*IONS, "TDS"))}
    result["proposal_id"] = digest_bytes(canonical_bytes({"file": snapshot["file_sha256"], "sheet": snapshot["sheet"], "proposal": result}))
    return result


def confirm(snapshot, proposal, decisions, *, actor):
    """Explicit application mapping, never DetectionReport confirmation or unit conversion."""
    if not isinstance(decisions, dict):
        raise ValidationError("请选择并确认每项映射")
    if proposal["blockers"]:
        raise ValidationError("；".join(proposal["blockers"]))
    if decisions.get("proposal_id") != proposal["proposal_id"]:
        raise ValidationError("映射候选已变化，请重新查看并逐项确认")
    if decisions.get("mapping_confirmed") is not True or decisions.get("exclusions_confirmed") is not True:
        raise ValidationError("必须明确确认字段映射及排除行清单")
    reason = decisions.get("reason", "")
    if not isinstance(reason, str) or len(reason.strip()) < 5:
        raise ValidationError("确认原因至少5字")
    basis = decisions.get("basis_type")
    if basis not in ("原始检测记录", "实验室说明", "用户核对"):
        raise ValidationError("请选择确认依据类型")
    selected = decisions.get("conflict_selections", {})
    if not isinstance(selected, dict) or set(selected) != {c["field"] for c in proposal["conflicts"]}:
        raise ValidationError("每一组冲突都必须明确选择；不允许沿用比值建议作为选择")
    for group in proposal["conflicts"]:
        choice = selected[group["field"]]
        if type(choice) is not int or choice not in (0, *group["columns"]):
            raise ValidationError("冲突选择必须是当前组的实际列，或明确全部保留参考")
    extra_exclusions = decisions.get("extra_excluded_rows", [])
    if (not isinstance(extra_exclusions, list) or any(type(r) is not int or r not in proposal["included_rows"] for r in extra_exclusions)
            or len(set(extra_exclusions)) != len(extra_exclusions)):
        raise ValidationError("额外排除行必须来自当前样品候选；不得添加不存在的行")
    rows = [r for r in proposal["included_rows"] if r not in extra_exclusions]
    if not rows:
        raise ValidationError("排除后没有样品；请重新指定数据范围")
    units = decisions.get("units", {})
    if not isinstance(units, dict) or decisions.get("units_confirmed") is not True:
        raise ValidationError("单位缺失不得默认；请明确确认单位")
    allowed_unit_columns = {str(c["column"]) for c in proposal["columns"]
        if c["field"] and (c["field"] not in selected or selected[c["field"]] == c["column"])}
    if set(units) - allowed_unit_columns:
        raise ValidationError("单位表含未选中列；请只对选中的输入列设置单位")
    columns = []
    effective = {}
    for column in proposal["columns"]:
        col, field = column["column"], column["field"]
        selected_field = field if field not in selected or selected[field] == col else None
        if selected_field:
            effective[selected_field] = col
        unit = units.get(str(col)) if selected_field else None
        if selected_field in (*IONS, "TDS"):
            allowed = ("mg/L", "mmol/L", "meq/L") if selected_field in IONS else ("mg/L",)
            if unit not in allowed:
                raise ValidationError(f"{column['letter']}列 {selected_field} 单位需明确选择；本批不做换算")
        elif selected_field in ("EC", "TEMP", "pH"):
            allowed = {"EC": ("µS/cm", "mS/cm"), "TEMP": ("°C",), "pH": ("无量纲",)}[selected_field]
            if unit not in allowed:
                raise ValidationError(f"{selected_field}须明确单位，不能使用离子批量单位")
        role = ("样品编号" if col == proposal["settings"]["sample_column"] else
                "用户选定输入列（未清洗、未计算）" if selected_field else
                "用户参考列(疑似meq/L)" if field in selected else "用户参考列")
        columns.append({**column, "selected_field": selected_field, "role": role,
                        "confirmed_unit": unit, "participates_in_future_input": bool(selected_field)})
    if not any(field in IONS for field in effective):
        raise ValidationError("至少明确选择一个离子列；参考列不作为输入")
    sample_col = proposal["settings"]["sample_column"]
    counts = Counter(snapshot["cells"][r-1][sample_col-1]["raw_text"].strip() for r in rows)
    sample_ids = sorted(counts)
    return {"status": "completed", "scope": "import_mapping_only", "proposal_id": proposal["proposal_id"],
        "settings": proposal["settings"], "effective_columns": effective, "columns": columns,
        "included_rows": rows, "excluded_rows": proposal["excluded_rows"] + [
            {"row": row, "reason": "用户明确排除", "values": [c["value"] for c in snapshot["cells"][row-1]]}
            for row in extra_exclusions],
        "sample_ids": sample_ids, "sample_row_count": len(rows),
        "duplicate_sample_ids": {key:count for key,count in counts.items() if count>1},
        "decisions": decisions, "actor": actor,
        "formal_gate_affected": False, "future_steps": "not_implemented"}
