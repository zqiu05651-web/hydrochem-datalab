"""阶段2b-2a：安全公式解析与原始/修正工作表配对。

该模块只读消费阶段2a的WorkbookRecord/LayoutReport；不执行Excel公式、不修改源表，
不决定原始/修正数据哪套作为最终分析数据。歧义以需人工确认问题返回。"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from io_excel import SheetRecord, WorkbookRecord
from layout_detect import LayoutReport, detect_layout
from trace import trace_id_for

__all__ = [
    "FormulaFlag",
    "SheetClassification",
    "PairingIssue",
    "PairingConfirmation",
    "DifferenceRow",
    "PairingReport",
    "parse_formula",
    "identify_formulas",
    "classify_sheet",
    "pair_workbook_sheets",
]

_CELL_RE = re.compile(r"\$?([A-Za-z]{1,3})\$?([1-9][0-9]*)")
_NUMBER_RE = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")
_MAX_ROW, _MAX_COL = 1_048_576, 16_384


@dataclass(frozen=True)
class _Ref:
    sheet: str
    cell: str
    row: int
    column: int


@dataclass(frozen=True)
class _Token:
    kind: str
    value: Any


@dataclass(frozen=True)
class _Expr:
    ref: Optional[_Ref] = None
    multiplier: Optional[float] = None
    constant: Optional[float] = None

    @property
    def is_constant(self) -> bool:
        return self.ref is None


def _column_number(letters: str) -> int:
    value = 0
    for char in letters.upper():
        value = value * 26 + ord(char) - ord("A") + 1
    return value


def _make_ref(text: str, sheet: str) -> _Ref:
    match = _CELL_RE.fullmatch(text)
    if not match:
        raise ValueError("单元格引用格式无效")
    col, row = _column_number(match.group(1)), int(match.group(2))
    return _Ref(sheet, f"{match.group(1).upper()}{row}", row, col)


def _tokenize(formula: str, current_sheet: str) -> list[_Token]:
    if not isinstance(formula, str) or not formula.startswith("="):
        raise ValueError("公式必须以=开头")
    source = formula[1:]
    tokens: list[_Token] = []
    i = 0
    while i < len(source):
        if source[i].isspace():
            i += 1
            continue
        char = source[i]
        if char in "*/()":
            tokens.append(_Token(char, char))
            i += 1
            continue
        if char == "'":
            j, name = i + 1, []
            while j < len(source):
                if source[j] == "'":
                    if j + 1 < len(source) and source[j + 1] == "'":
                        name.append("'")
                        j += 2
                        continue
                    break
                name.append(source[j])
                j += 1
            if j >= len(source) or j + 1 >= len(source) or source[j + 1] != "!":
                raise ValueError("带引号的工作表引用格式无效")
            start = j + 2
            while start < len(source) and source[start].isspace():
                start += 1
            match = _CELL_RE.match(source, start)
            if not match:
                raise ValueError("工作表引用缺少单元格地址")
            tokens.append(_Token("REF", _make_ref(match.group(), "".join(name))))
            i = match.end()
            continue

        bang = source.find("!", i)
        boundaries = [p for p in (source.find(op, i) for op in "*/()+") if p >= 0]
        boundary = min(boundaries) if boundaries else len(source)
        if bang >= 0 and bang < boundary:
            sheet_name = source[i:bang].strip()
            start = bang + 1
            while start < len(source) and source[start].isspace():
                start += 1
            match = _CELL_RE.match(source, start)
            if not sheet_name or not match:
                raise ValueError("跨工作表引用格式无效")
            tokens.append(_Token("REF", _make_ref(match.group(), sheet_name)))
            i = match.end()
            continue

        match = _CELL_RE.match(source, i)
        if match:
            tokens.append(_Token("REF", _make_ref(match.group(), current_sheet)))
            i = match.end()
            continue
        match = _NUMBER_RE.match(source, i)
        if match:
            value = float(match.group())
            if not math.isfinite(value):
                raise ValueError("公式常数不是有限数")
            tokens.append(_Token("NUMBER", value))
            i = match.end()
            continue
        raise ValueError(f"不支持的公式语法（位置 {i + 1}）")
    tokens.append(_Token("EOF", None))
    return tokens


class _Parser:
    def __init__(self, tokens: list[_Token]):
        self.tokens, self.index = tokens, 0

    def peek(self) -> _Token:
        return self.tokens[self.index]

    def take(self, kind: str) -> _Token:
        token = self.peek()
        if token.kind != kind:
            raise ValueError(f"需要{kind}，实际为{token.kind}")
        self.index += 1
        return token

    def parse(self) -> _Expr:
        result = self.expression()
        if self.peek().kind != "EOF":
            raise ValueError("公式存在未解析内容")
        if result.ref is None or result.multiplier is None:
            raise ValueError("公式必须且只能依赖一个单元格")
        if not math.isfinite(result.multiplier):
            raise ValueError("公式倍率不是有限数")
        return result

    def expression(self) -> _Expr:
        value = self.factor()
        while self.peek().kind in ("*", "/"):
            op = self.peek().kind
            self.index += 1
            value = self.combine(value, self.factor(), op)
        return value

    def factor(self) -> _Expr:
        token = self.peek()
        if token.kind == "NUMBER":
            self.index += 1
            return _Expr(constant=token.value)
        if token.kind == "REF":
            self.index += 1
            return _Expr(ref=token.value, multiplier=1.0)
        if token.kind == "(":
            self.index += 1
            value = self.expression()
            self.take(")")
            return value
        raise ValueError(f"不支持的公式因子：{token.kind}")

    @staticmethod
    def combine(left: _Expr, right: _Expr, op: str) -> _Expr:
        if left.is_constant and right.is_constant:
            if op == "/" and right.constant == 0:
                raise ValueError("公式常数除零")
            result = left.constant * right.constant if op == "*" else left.constant / right.constant
            if not math.isfinite(result):
                raise ValueError("公式常数计算结果不是有限数")
            return _Expr(constant=result)
        if not left.is_constant and not right.is_constant:
            raise ValueError("公式含多个单元格引用")
        if not left.is_constant:
            if op == "*":
                return _Expr(ref=left.ref, multiplier=left.multiplier * right.constant)
            if right.constant == 0:
                raise ValueError("公式倍率除零")
            return _Expr(ref=left.ref, multiplier=left.multiplier / right.constant)
        if op == "*":
            return _Expr(ref=right.ref, multiplier=left.constant * right.multiplier)
        raise ValueError("常数除以单元格不属于允许的公式形式")


@dataclass(frozen=True)
class FormulaFlag:
    sheet: str
    cell: str
    formula_text: str
    multiplier: Optional[float]
    source_sheet: Optional[str]
    source_cell: Optional[str]
    cached_value: Any
    status: str
    reason: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _record_at(sheet: SheetRecord, address: str):
    for row in sheet.grid:
        for record in row:
            if record is not None and record.address == address:
                return record
    return None


def parse_formula(formula: str, *, sheet: str, workbook: WorkbookRecord, cell: str = "") -> FormulaFlag:
    try:
        expr = _Parser(_tokenize(formula, sheet)).parse()
    except Exception as exc:
        return FormulaFlag(sheet, cell, formula, None, None, None, None, "含公式，未解析", str(exc))
    source = next((item for item in workbook.sheets if item.name == expr.ref.sheet), None)
    if source is None:
        return FormulaFlag(sheet, cell, formula, None, expr.ref.sheet, expr.ref.cell, None, "引用无效", f"不存在工作表：{expr.ref.sheet}")
    record = source.cell(expr.ref.row, expr.ref.column)
    if record is None:
        return FormulaFlag(sheet, cell, formula, None, expr.ref.sheet, expr.ref.cell, None, "引用无效", f"单元格不存在：{expr.ref.sheet}!{expr.ref.cell}")
    return FormulaFlag(sheet, cell, formula, expr.multiplier, expr.ref.sheet, expr.ref.cell, None, "parsed")


def identify_formulas(workbook: WorkbookRecord) -> tuple[FormulaFlag, ...]:
    flags = []
    for sheet in workbook.sheets:
        if not sheet.formulas_available:
            continue
        for address, formula in sheet.formulas.items():
            flag = parse_formula(formula, sheet=sheet.name, workbook=workbook, cell=address)
            record = _record_at(sheet, address)
            flags.append(
                FormulaFlag(
                    flag.sheet,
                    flag.cell,
                    flag.formula_text,
                    flag.multiplier,
                    flag.source_sheet,
                    flag.source_cell,
                    None if record is None else record.cached_value,
                    flag.status,
                    flag.reason,
                )
            )
    return tuple(flags)


@dataclass(frozen=True)
class SheetClassification:
    sheet: str
    role: str
    water_type: Optional[str]
    needs_confirmation: bool
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def classify_sheet(sheet: SheetRecord) -> SheetClassification:
    fragments = [sheet.name]
    for row in sheet.grid[:10]:
        fragments.extend(cell.raw_text for cell in row[:12] if cell and cell.raw_text)
    text = " ".join(fragments).casefold()
    corrected = any(token in text for token in ("修正", "校正", "corrected", "correction"))
    ground = any(token in text for token in ("地下水", "groundwater", "ground water"))
    surface = any(token in text for token in ("地表水", "surface water", "surfacewater"))
    water = "groundwater" if ground and not surface else "surface_water" if surface and not ground else None
    reasons = []
    if ground and surface:
        reasons.append("同时出现地下水和地表水标识")
    if water is None:
        reasons.append("未识别水体类型")
    return SheetClassification(sheet.name, "corrected" if corrected else "raw", water, bool(reasons), tuple(reasons))


@dataclass(frozen=True)
class PairingIssue:
    issue_id: str
    code: str
    message: str
    requires_confirmation: bool = True
    sheet: Optional[str] = None
    sample_id: Optional[str] = None
    ion: Optional[str] = None
    cells: tuple[str, ...] = ()
    trace_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass(frozen=True)
class PairingConfirmation:
    issue_id: str
    confirmed_by: str
    confirmed_at: str
    rationale: str
    trace_ids: tuple[str, ...]

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass(frozen=True)
class DifferenceRow:
    water_type: str
    sample_id: str
    raw_sample_id: str
    corrected_sample_id: str
    ion: str
    raw_sheet: str
    raw_cell: str
    raw_trace_id: str
    raw_value: Any
    corrected_sheet: str
    corrected_cell: str
    corrected_trace_id: str
    corrected_value: Any
    ratio: Optional[float]
    formula_multiplier: Optional[float]
    formula_multiplier_matches: Optional[bool]
    formula_source_matches_pair: Optional[bool]
    status: str

    @property
    def formula_consistent(self) -> Optional[bool]:
        return self.formula_multiplier_matches

    @property
    def match_status(self) -> str:
        return self.status

    def to_dict(self) -> dict:
        return {**self.__dict__, "formula_consistent": self.formula_consistent, "match_status": self.match_status}


@dataclass(frozen=True)
class _Datum:
    sample_id: str
    raw_sample_id: str
    ion: str
    sheet: str
    cell: str
    trace_id: str
    value: Any


@dataclass
class _Snapshot:
    sheet: SheetRecord
    layout: LayoutReport
    classification: SheetClassification
    data: dict[tuple[str, str], list[_Datum]] = field(default_factory=dict)
    samples: dict[str, list[int]] = field(default_factory=dict)
    unknown_columns: list[dict] = field(default_factory=list)


@dataclass
class PairingReport:
    formula_flags: tuple[FormulaFlag, ...]
    classifications: tuple[SheetClassification, ...]
    differences: tuple[DifferenceRow, ...]
    issues: tuple[PairingIssue, ...]
    unrecognized_columns: tuple[dict, ...] = ()
    tolerance: float = 0.01
    confirmations: list[PairingConfirmation] = field(default_factory=list)

    @property
    def unresolved_issues(self) -> tuple[PairingIssue, ...]:
        resolved = {item.issue_id for item in self.confirmations}
        return tuple(item for item in self.issues if item.requires_confirmation and item.issue_id not in resolved)

    @property
    def is_ready_for_computation(self) -> bool:
        return not self.unresolved_issues

    def confirm(self, issue_id: str, *, confirmed_by: str, rationale: str, trace_ids: tuple[str, ...] = ()) -> PairingConfirmation:
        issue = next((item for item in self.issues if item.issue_id == issue_id), None)
        if issue is None:
            raise KeyError(f"未知配对问题：{issue_id}")
        if not confirmed_by.strip() or not rationale.strip():
            raise ValueError("确认人和确认依据不能为空")
        if trace_ids and not set(trace_ids) <= set(issue.trace_ids):
            raise ValueError("确认记录包含不属于该问题的 trace_id")
        existing = next((item for item in self.confirmations if item.issue_id == issue_id), None)
        if existing is not None:
            return existing
        item = PairingConfirmation(
            issue_id,
            confirmed_by,
            datetime.now().astimezone().isoformat(timespec="seconds"),
            rationale.strip(),
            tuple(trace_ids or issue.trace_ids),
        )
        self.confirmations.append(item)
        return item

    def to_dict(self) -> dict:
        return {
            "formula_flags": [item.to_dict() for item in self.formula_flags],
            "classifications": [item.to_dict() for item in self.classifications],
            "differences": [item.to_dict() for item in self.differences],
            "issues": [item.to_dict() for item in self.issues],
            "confirmations": [item.to_dict() for item in self.confirmations],
            "unresolved_issue_ids": [item.issue_id for item in self.unresolved_issues],
            "is_ready_for_computation": self.is_ready_for_computation,
            "unrecognized_columns": list(self.unrecognized_columns),
            "tolerance": self.tolerance,
        }

    def register_unresolved(self, detection_report) -> None:
        from detection_report import ConfirmationItem
        for issue in self.unresolved_issues:
            detection_report.add(ConfirmationItem(
                error_type=issue.code,
                message=issue.message,
                sheet=issue.sheet,
                sample_id=issue.sample_id,
                ion=issue.ion,
                conflicting_cells=issue.cells,
                conflicting_trace_ids=issue.trace_ids,
            ))


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _make_datum(workbook: WorkbookRecord, sheet: SheetRecord, sample: str, raw_sample: str, ion: str, cell) -> _Datum:
    value = cell.cached_value if cell.is_formula else cell.value
    return _Datum(sample, raw_sample, ion, sheet.name, cell.address, trace_id_for(workbook.sha256, sheet.name, cell.address), value)


def _snapshot(workbook: WorkbookRecord, sheet: SheetRecord, classification: SheetClassification) -> _Snapshot:
    layout = detect_layout(sheet)
    snapshot = _Snapshot(sheet, layout, classification)
    if layout.layout_type != "horizontal":
        return snapshot
    sample_pos = next((item for item in layout.sample_positions if "column" in item), None)
    if sample_pos is None or layout.data_start_row is None or layout.data_end_row is None:
        return snapshot
    sample_col = sample_pos["column"]
    ion_cols = {ion: pos["column"] for ion, pos in layout.ion_positions.items() if "column" in pos}
    used_cols = {sample_col, *ion_cols.values()}
    for row in range(layout.data_start_row, layout.data_end_row + 1):
        sample_cell = sheet.cell(row, sample_col)
        sample = "" if sample_cell is None else sample_cell.raw_text.strip()
        raw_sample = "" if sample_cell is None else sample_cell.raw_text
        if not sample:
            continue
        snapshot.samples.setdefault(sample, []).append(row)
        for ion, column in ion_cols.items():
            cell = sheet.cell(row, column)
            if cell is not None:
                snapshot.data.setdefault((sample, ion), []).append(_make_datum(workbook, sheet, sample, raw_sample, ion, cell))
    for column in range(1, sheet.max_column + 1):
        if column in used_cols:
            continue
        header = []
        for row in (*layout.header_rows, *((layout.unit_row,) if layout.unit_row else ())):
            cell = sheet.cell(row, column)
            if cell is not None and cell.raw_text.strip():
                header.append(cell.raw_text.strip())
        values = []
        for sample, rows in snapshot.samples.items():
            for row in rows:
                cell = sheet.cell(row, column)
                if cell is not None and not cell.is_blank:
                    values.append({
                        "sample_id": sample,
                        "cell": cell.address,
                        "raw_value": cell.raw_text,
                        "trace_id": trace_id_for(workbook.sha256, sheet.name, cell.address),
                    })
        if header or values:
            snapshot.unknown_columns.append({
                "sheet": sheet.name,
                "column": column,
                "header": " / ".join(header),
                "values": values,
            })
    return snapshot


def _issue_id(code: str, sheet: str, sample: str = "", ion: str = "", cells: tuple[str, ...] = ()) -> str:
    return "|".join((code, sheet, sample, ion, *cells))


def pair_workbook_sheets(workbook: WorkbookRecord, *, tolerance: float = 0.01) -> PairingReport:
    if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)) or not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("tolerance 必须是非负有限比例，例如 0.01 表示1%")
    formula_flags = identify_formulas(workbook)
    flags = {(item.sheet, item.cell): item for item in formula_flags}
    classifications = tuple(classify_sheet(sheet) for sheet in workbook.sheets)
    sheet_map = {sheet.name: sheet for sheet in workbook.sheets}
    snapshots = {
        item.sheet: _snapshot(workbook, sheet_map[item.sheet], item)
        for item in classifications
    }
    issues: list[PairingIssue] = []
    differences: list[DifferenceRow] = []
    for classification in classifications:
        if classification.needs_confirmation:
            issues.append(PairingIssue(
                _issue_id("SHEET_CLASSIFICATION", classification.sheet),
                "SHEET_CLASSIFICATION",
                "；".join(classification.reasons),
                sheet=classification.sheet,
            ))
        snapshot = snapshots[classification.sheet]
        if snapshot.layout.needs_confirmation:
            issues.append(PairingIssue(
                _issue_id("LAYOUT_UNCERTAIN", classification.sheet),
                "LAYOUT_UNCERTAIN",
                "版面识别需确认：" + "；".join(snapshot.layout.notes),
                sheet=classification.sheet,
            ))
        for sample, rows in snapshot.samples.items():
            if len(rows) > 1:
                cells = tuple(f"{classification.sheet}!{row}" for row in rows)
                raw_ids = {
                    (sheet_map[classification.sheet].cell(row, next(
                        item["column"] for item in snapshot.layout.sample_positions if "column" in item
                    )).raw_text)
                    for row in rows
                }
                issues.append(PairingIssue(
                    _issue_id("DUPLICATE_SAMPLE_ID", classification.sheet, sample, cells=cells),
                    "DUPLICATE_SAMPLE_ID",
                    f"工作表 {classification.sheet!r} 中样品 {sample!r} 编号重复，未合并",
                    sheet=classification.sheet,
                    sample_id=sample,
                    cells=cells,
                ))
                if len(raw_ids) > 1:
                    issues.append(PairingIssue(
                        _issue_id("SAMPLE_ID_NORMALIZATION_COLLISION", classification.sheet, sample, cells=cells),
                        "SAMPLE_ID_NORMALIZATION_COLLISION",
                        f"样品编号 {sorted(raw_ids)!r} 去除首尾空格后均为 {sample!r}；保留原编号并阻止自动合并",
                        sheet=classification.sheet,
                        sample_id=sample,
                        cells=cells,
                    ))

    raw_by_type: dict[str, list[_Snapshot]] = {}
    corrected_by_type: dict[str, list[_Snapshot]] = {}
    for classification in classifications:
        if classification.water_type is None:
            continue
        target = corrected_by_type if classification.role == "corrected" else raw_by_type
        target.setdefault(classification.water_type, []).append(snapshots[classification.sheet])

    for water in sorted(set(raw_by_type) | set(corrected_by_type)):
        raw_sheets, corrected_sheets = raw_by_type.get(water, []), corrected_by_type.get(water, [])
        if len(raw_sheets) != 1 or len(corrected_sheets) != 1:
            names = tuple(item.sheet.name for item in raw_sheets + corrected_sheets)
            issues.append(PairingIssue(
                _issue_id("PAIRING_AMBIGUOUS", "/".join(names)),
                "PAIRING_AMBIGUOUS",
                f"{water} 需要唯一原始表和唯一修正表；当前原始{len(raw_sheets)}张、修正{len(corrected_sheets)}张",
                sheet="/".join(names),
            ))
            continue
        raw, corrected = raw_sheets[0], corrected_sheets[0]
        raw_ids = {sample for sample, rows in raw.samples.items() if len(rows) == 1}
        corrected_ids = {sample for sample, rows in corrected.samples.items() if len(rows) == 1}
        for sample in sorted(corrected_ids - raw_ids):
            row = corrected.samples[sample][0]
            issues.append(PairingIssue(
                _issue_id("RAW_SAMPLE_MISSING", raw.sheet.name, sample),
                "RAW_SAMPLE_MISSING",
                f"修正表有样品 {sample!r}，原始表缺失",
                sheet=raw.sheet.name,
                sample_id=sample,
                cells=(f"{corrected.sheet.name}!{row}",),
            ))
        for sample in sorted(raw_ids - corrected_ids):
            row = raw.samples[sample][0]
            issues.append(PairingIssue(
                _issue_id("CORRECTED_SAMPLE_MISSING", corrected.sheet.name, sample),
                "CORRECTED_SAMPLE_MISSING",
                f"原始表有样品 {sample!r}，修正表缺失",
                sheet=corrected.sheet.name,
                sample_id=sample,
                cells=(f"{raw.sheet.name}!{row}",),
            ))
        ions = {ion for sample, ion in raw.data} | {ion for sample, ion in corrected.data}
        for sample in sorted(raw_ids & corrected_ids):
            for ion in sorted(ions):
                raw_matches = raw.data.get((sample, ion), [])
                corrected_matches = corrected.data.get((sample, ion), [])
                if len(raw_matches) != 1 or len(corrected_matches) != 1:
                    code = "RAW_ION_MISSING" if not raw_matches else "CORRECTED_ION_MISSING" if not corrected_matches else "ION_PAIR_AMBIGUOUS"
                    all_data = raw_matches + corrected_matches
                    issues.append(PairingIssue(
                        _issue_id(code, corrected.sheet.name, sample, ion),
                        code,
                        f"样品 {sample!r} 离子 {ion} 无法唯一配对（原始{len(raw_matches)}条、修正{len(corrected_matches)}条）",
                        sheet=corrected.sheet.name,
                        sample_id=sample,
                        ion=ion,
                        cells=tuple(item.cell for item in all_data),
                        trace_ids=tuple(item.trace_id for item in all_data),
                    ))
                    continue
                original, changed = raw_matches[0], corrected_matches[0]
                raw_value, corrected_value = _number(original.value), _number(changed.value)
                ratio = corrected_value / raw_value if raw_value not in (None, 0) and corrected_value is not None else None
                flag = flags.get((changed.sheet, changed.cell))
                formula_matches = source_matches = None
                status = "numeric_pair" if ratio is not None else "values_not_comparable"
                if flag is not None:
                    if flag.status == "parsed":
                        source_matches = (flag.source_sheet, flag.source_cell) == (original.sheet, original.cell)
                        formula_matches = (
                            abs(ratio - flag.multiplier) <= abs(flag.multiplier) * tolerance
                            if ratio is not None else None
                        )
                        if not source_matches:
                            status = "公式来源与配对不一致，需人工确认"
                            code, message = "FORMULA_SOURCE_MISMATCH", f"公式引用 {flag.source_sheet}!{flag.source_cell} 与配对原始单元格 {original.sheet}!{original.cell} 不一致"
                        elif ratio is None:
                            status = "公式含缓存缺失或数值不可比较，需人工确认"
                            code, message = "FORMULA_CACHE_UNAVAILABLE", f"公式单元格 {changed.sheet}!{changed.cell} 无可比较数值缓存"
                        elif not formula_matches:
                            status = "公式倍率与数值倍率不一致，需人工确认"
                            code, message = "FORMULA_RATIO_MISMATCH", f"数值倍率 {ratio:g} 与公式倍率 {flag.multiplier:g} 差异超过 {tolerance:.2%}"
                        else:
                            code = message = ""
                        if code:
                            issues.append(PairingIssue(
                                _issue_id(code, changed.sheet, sample, ion, (changed.cell, original.cell)),
                                code,
                                message,
                                sheet=changed.sheet,
                                sample_id=sample,
                                ion=ion,
                                cells=(changed.cell, original.cell),
                                trace_ids=(changed.trace_id, original.trace_id),
                            ))
                    else:
                        status = f"{flag.status}，需人工确认"
                    issues.append(PairingIssue(
                        _issue_id("FORMULA_DERIVED", changed.sheet, sample, ion, (changed.cell,)),
                        "FORMULA_DERIVED",
                        "由公式派生，需用户确认依据",
                        sheet=changed.sheet,
                        sample_id=sample,
                        ion=ion,
                        cells=(changed.cell,),
                        trace_ids=(changed.trace_id,),
                    ))
                differences.append(DifferenceRow(
                    water, sample, original.raw_sample_id, changed.raw_sample_id, ion,
                    original.sheet, original.cell, original.trace_id, original.value,
                    changed.sheet, changed.cell, changed.trace_id, changed.value,
                    ratio, None if flag is None else flag.multiplier,
                    formula_matches, source_matches, status,
                ))
    for flag in formula_flags:
        if flag.status in ("含公式，未解析", "引用无效") and not any(
            issue.sheet == flag.sheet and flag.cell in issue.cells for issue in issues
        ):
            issues.append(PairingIssue(
                _issue_id(flag.status, flag.sheet, cells=(flag.cell,)),
                flag.status,
                f"公式 {flag.sheet}!{flag.cell}：{flag.reason or flag.status}",
                sheet=flag.sheet,
                cells=(flag.cell,),
            ))
    derived_locations = {
        (issue.sheet, issue.cells[0])
        for issue in issues
        if issue.code == "FORMULA_DERIVED" and issue.cells
    }
    for flag in formula_flags:
        if (flag.sheet, flag.cell) in derived_locations:
            continue
        issues.append(PairingIssue(
            _issue_id("FORMULA_DERIVED", flag.sheet, cells=(flag.cell,)),
            "FORMULA_DERIVED",
            "由公式派生，需用户确认依据",
            sheet=flag.sheet,
            cells=(flag.cell,),
            trace_ids=(trace_id_for(workbook.sha256, flag.sheet, flag.cell),),
        ))
    unknown = tuple(item for snapshot in snapshots.values() for item in snapshot.unknown_columns)
    return PairingReport(formula_flags, classifications, tuple(differences), tuple(issues), unknown, float(tolerance))
