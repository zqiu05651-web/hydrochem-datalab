"""数据清洗（阶段2b-1）：BDL 识别与替代、非正常值标记、单位/K+Na 状态。

只标记、不删除、不改原始数据
----------------------------
* 清洗结果写入独立记录（:class:`CleaningRecord`），通过 ``trace_id`` 与阶段2a的
  ``TraceTable`` 关联；**不修改** ``CellTrace``、不修改 Excel 文件。
* ``raw_text`` 与 ``parsed_value`` 原样保留；BDL 的 ``parsed_value`` 是 NaN，
  替代值只写进 ``analysis_value`` / ``bdl_replacement_value``，并标
  ``value_type="BDL_replacement"``。
* 负值、非数值、空值、重复样品编号只登记 ``CleaningIssue``，不删除、不改为 0。
* 单位缺失/未确认/不受支持时只登记问题并阻止进入 CBE（通过 ``DetectionReport``），
  **不默认 mg/L、不做单位换算**。

BDL 处理方式
------------
``0`` 替代为 0（默认）；``1`` 替代为检出限一半；``2`` 替代为检出限。
``ND``/``未检出``/``—`` 这类无法解析检出限的写法，方式 1/2 会标
``UNPARSEABLE_BDL`` 并要求提供检出限，**不推测**。
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping, Optional, Sequence

import pandas as pd

from column_mapper import extract_unit
from core.duplicate_utils import MultipleMatchError, ensure_unique, match_all
from core.units import UnitError, UnknownUnitError, canonical_unit

__all__ = [
    "BDL_METHOD_ZERO",
    "BDL_METHOD_HALF",
    "BDL_METHOD_LIMIT",
    "DEFAULT_BDL_METHOD",
    "BDL_METHOD_LABELS",
    "UNIT_HEADER",
    "UNIT_CONFIRMED",
    "UNIT_MISSING",
    "UNIT_ASSUMED",
    "UNIT_UNSUPPORTED",
    "BdlDetection",
    "CleaningIssue",
    "CleaningRecord",
    "CleaningResult",
    "detect_bdl",
    "bdl_replacement_value",
    "clean_records",
]

BDL_METHOD_ZERO = 0
BDL_METHOD_HALF = 1
BDL_METHOD_LIMIT = 2
DEFAULT_BDL_METHOD = BDL_METHOD_ZERO
BDL_METHOD_LABELS = {
    BDL_METHOD_ZERO: "替代为 0",
    BDL_METHOD_HALF: "替代为检出限一半",
    BDL_METHOD_LIMIT: "替代为检出限",
}

UNIT_HEADER = "header"          # 表头/单位行识别到的单位，可直接用于换算
UNIT_CONFIRMED = "confirmed"    # 用户明确确认过的单位
UNIT_MISSING = "missing"        # 没有单位
UNIT_ASSUMED = "assumed"        # 用户"假定"的单位，仍需确认
UNIT_UNSUPPORTED = "unsupported"  # 阶段1不支持的单位（如 μg/L）

_VALUE_TYPE_MEASURED = "measured"
_VALUE_TYPE_BDL = "BDL_replacement"
_VALUE_TYPE_FORMULA = "formula_derived"

_LT_PATTERN = re.compile(
    r"^\s*(?:<=|[<≤])\s*(?P<limit>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*$"
)
_UNKNOWN_LIMIT_PATTERN = re.compile(r"^<\s*检出限$")
_ND_EN = {"nd", "n.d.", "n.d", "n/d", "not detected", "non-detect", "non detect"}
_ND_ZH = {"未检出", "未测出", "低于检出限", "低于检测限"}
_DASHES = {"—", "–", "−", "-", "--", "---", "/"}


@dataclass(frozen=True)
class BdlDetection:
    """一次 BDL 识别的结果。"""

    raw_text: str
    is_bdl: bool
    token_type: Optional[str]
    detection_limit: Optional[float]
    limit_parsed: bool
    reason: str

    def to_dict(self) -> dict:
        return {
            "raw_text": self.raw_text,
            "is_bdl": self.is_bdl,
            "token_type": self.token_type,
            "detection_limit": self.detection_limit,
            "limit_parsed": self.limit_parsed,
            "reason": self.reason,
        }


def detect_bdl(raw_text: object) -> BdlDetection:
    """识别 ``<0.05`` / ND / n.d. / 未检出 / 破折号 等低于检出限写法。"""
    text = "" if raw_text is None else str(raw_text)
    normalized = unicodedata.normalize("NFKC", text).strip()
    if not normalized:
        return BdlDetection(text, False, None, None, False, "空文本")

    match = _LT_PATTERN.match(normalized)
    if match:
        limit = float(match.group("limit"))
        return BdlDetection(
            raw_text=text,
            is_bdl=True,
            token_type="less_than",
            detection_limit=limit,
            limit_parsed=True,
            reason=f"小于检出限写法，检出限={limit:g}",
        )

    if _UNKNOWN_LIMIT_PATTERN.fullmatch(normalized):
        return BdlDetection(
            raw_text=text,
            is_bdl=True,
            token_type="unknown_limit",
            detection_limit=None,
            limit_parsed=False,
            reason="小于检出限写法未提供具体数值，不能推测检出限",
        )

    lowered = normalized.lower()
    if lowered in _ND_EN:
        return BdlDetection(text, True, "nd_en", None, False, "英文未检出写法（无检出限）")
    if normalized in _ND_ZH:
        return BdlDetection(text, True, "nd_zh", None, False, "中文未检出写法（无检出限）")
    if normalized in _DASHES:
        return BdlDetection(text, True, "dash", None, False, "破折号/斜线表示未检出或缺失（无检出限）")
    return BdlDetection(text, False, None, None, False, "不是 BDL 写法")


def bdl_replacement_value(
    detection: BdlDetection, method: int = DEFAULT_BDL_METHOD
) -> tuple[Optional[float], str]:
    """按处理方式给出替代值；无法执行时返回 ``(None, 原因)``。"""
    if method not in BDL_METHOD_LABELS:
        raise ValueError(f"未知的 BDL 处理方式：{method!r}；只支持 0/1/2")
    if not detection.is_bdl:
        return None, "不是 BDL，无需替代"
    if detection.token_type == "unknown_limit":
        return None, "未知检出限表达式不能自动替代；不得推测检出限"
    if method == BDL_METHOD_ZERO:
        return 0.0, "按方式 0 替代为 0"
    if not detection.limit_parsed or detection.detection_limit is None:
        return None, "无法解析检出限，不能执行方式 1/2；请提供检出限或改用方式 0"
    if method == BDL_METHOD_HALF:
        return detection.detection_limit / 2.0, "按方式 1 替代为检出限一半"
    return detection.detection_limit, "按方式 2 替代为检出限"


@dataclass(frozen=True)
class CleaningIssue:
    """一条清洗问题（只标记，不修改数据）。"""

    issue_type: str
    message: str
    trace_id: Optional[str] = None
    sample_id: Optional[str] = None
    ion: Optional[str] = None
    sheet: Optional[str] = None
    cell_address: Optional[str] = None
    severity: str = "warning"
    requires_confirmation: bool = False
    related_trace_ids: tuple = ()

    # 供 DetectionReport 使用的兼容字段
    @property
    def error_type(self) -> str:
        return self.issue_type

    @property
    def requires_manual_confirmation(self) -> bool:
        return self.requires_confirmation

    @property
    def conflicting_cells(self) -> tuple:
        return (self.cell_address,) if self.cell_address else ()

    @property
    def conflicting_trace_ids(self) -> tuple:
        if self.related_trace_ids:
            return tuple(self.related_trace_ids)
        return (self.trace_id,) if self.trace_id else ()

    def to_dict(self) -> dict:
        return {
            "error_type": self.issue_type,
            "issue_type": self.issue_type,
            "message": self.message,
            "severity": self.severity,
            "requires_manual_confirmation": self.requires_confirmation,
            "trace_id": self.trace_id,
            "sheet": self.sheet,
            "sample_id": self.sample_id,
            "ion": self.ion,
            "cell_address": self.cell_address,
            "conflicting_cells": list(self.conflicting_cells),
            "conflicting_trace_ids": list(self.conflicting_trace_ids),
        }


@dataclass(frozen=True)
class CleaningRecord:
    """一个"样品 × 离子"的清洗记录（含原始文本与替代值，不覆盖 trace）。"""

    trace_id: str
    sample_id: str
    ion: str
    sheet: str
    cell_address: str
    excel_row: int
    excel_column_letter: str
    raw_text: str
    parsed_value: Optional[float]
    is_bdl: bool
    detection_limit: Optional[float]
    bdl_method: Optional[int]
    analysis_value: Optional[float]
    bdl_replacement_value: Optional[float]
    is_bdl_replacement: bool
    value_type: str
    raw_unit: Optional[str]
    unit_status: str
    unit_confirmed_value: Optional[str]
    unit_confirmed_by: Optional[str]
    unit_confirmed_at: Optional[str]
    effective_unit: Optional[str]
    is_combined_k_na: bool
    requires_confirmation: bool
    issue_type: Optional[str]
    issue_detail: str
    batch_id: str
    processed_at: str

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass(frozen=True)
class CleaningResult:
    records: tuple
    issues: tuple
    units: dict
    bdl_method: int
    batch_id: str
    combined_columns: tuple = ()

    def to_dataframe(self) -> pd.DataFrame:
        columns = list(CleaningRecord.__dataclass_fields__)
        if not self.records:
            return pd.DataFrame(columns=columns)
        return pd.DataFrame([record.to_dict() for record in self.records], columns=columns)

    def query_all(self, sample_id: object, ion: str) -> tuple:
        """返回全部匹配记录（不去重、不覆盖、保持原顺序）。"""
        return tuple(match_all(self.records, sample_id, ion))

    def query(self, sample_id: object, ion: str) -> Optional[CleaningRecord]:
        """唯一匹配返回记录；无匹配返回 None；多条匹配抛 :class:`MultipleMatchError`。"""
        matches = self.query_all(sample_id, ion)
        return ensure_unique(matches, sample_id, ion)

    @property
    def blocking_reasons(self) -> tuple:
        return tuple(
            f"[{issue.issue_type}] {issue.message}"
            for issue in self.issues
            if issue.requires_confirmation
        )

    @property
    def bdl_count(self) -> int:
        return sum(1 for record in self.records if record.is_bdl)


def _unit_info(
    ion: str,
    raw_unit: Optional[str],
    status: str,
    confirmed_value: Optional[str],
    confirmed_by: Optional[str],
    confirmed_at: Optional[str],
) -> dict:
    if confirmed_value is not None:
        effective = confirmed_value
    elif status == UNIT_HEADER:
        effective = raw_unit
    else:
        effective = None
    return {
        "raw_unit": raw_unit,
        "status": status,
        "confirmed_value": confirmed_value,
        "confirmed_by": confirmed_by if confirmed_value is not None else None,
        "confirmed_at": confirmed_at if confirmed_value is not None else None,
        "effective_unit": effective,
    }


def clean_records(
    traces,
    *,
    bdl_method: int = DEFAULT_BDL_METHOD,
    batch_id: Optional[str] = None,
    unit_status: Optional[Mapping[str, str]] = None,
    unit_confirmed_values: Optional[Mapping[str, str]] = None,
    unit_confirmed_by: Optional[Mapping[str, str]] = None,
    unit_confirmed_at: Optional[Mapping[str, str] | str] = None,
    mapping_report=None,
    detection_report=None,
) -> CleaningResult:
    """清洗一张表的全部 trace，返回独立记录 + 问题清单。

    Parameters
    ----------
    traces : trace.TraceTable
        阶段2a 的追溯表（只读，不修改）。
    bdl_method : int
        0=替代 0（默认）/1=检出限一半/2=检出限。
    batch_id : str | None
        批次标识；缺省用当前时间生成。
    unit_status : Mapping[str, str] | None
        每个离子的单位状态：``header`` / ``confirmed`` / ``missing`` /
        ``assumed`` / ``unsupported``。缺省按 trace 的 ``raw_unit`` 推断：
        有单位→header，无单位→missing。
    unit_confirmed_by : Mapping[str, str] | None
        用户确认单位时记录确认人。
    mapping_report : ColumnMappingReport | None
        提供用于发现 ``K+Na`` 合并列（``Na_K``）。
    detection_report : detection_report.DetectionReport | None
        传入时把需要确认的问题登记进去（不会自动确认）。
    """
    if bdl_method not in BDL_METHOD_LABELS:
        raise ValueError(f"未知的 BDL 处理方式：{bdl_method!r}；只支持 0/1/2")
    if traces is None:
        raise TypeError("clean_records 需要 trace.TraceTable（阶段2a build_traces 的结果）")

    batch = batch_id or datetime.now().astimezone().strftime("B%Y%m%dT%H%M%S%z")
    processed_at = _now_iso()
    unit_status = dict(unit_status or {})
    unit_confirmed_values = dict(unit_confirmed_values or {})
    unit_confirmed_by = dict(unit_confirmed_by or {})
    if isinstance(unit_confirmed_at, str):
        confirmed_at_map = {ion: unit_confirmed_at for ion in unit_confirmed_values}
    else:
        confirmed_at_map = dict(unit_confirmed_at or {})
    issues: list = []
    records: list = []
    units: dict = {}

    trace_records = list(getattr(traces, "records", ()))
    ions = sorted({record.ion for record in trace_records})
    raw_units: dict = {}
    for record in trace_records:
        raw_units.setdefault(record.ion, record.raw_unit)

    # ---- 单位状态（确认值优先，原始单位另存） ----
    for ion in ions:
        raw_unit = raw_units.get(ion)
        confirmed_value: Optional[str] = None
        if ion in unit_confirmed_values:
            requested = unit_confirmed_values[ion]
            try:
                confirmed_value = canonical_unit(requested)
            except UnknownUnitError as exc:
                raise UnitError(
                    f"{ion} 的单位确认值 {requested!r} 不受支持；"
                    "只允许 mg/L、mmol/L、meq/L"
                ) from exc
            if confirmed_value not in ("mg/L", "mmol/L", "meq/L"):
                raise UnitError(
                    f"{ion} 的单位确认值 {requested!r} 不受支持；"
                    "只允许 mg/L、mmol/L、meq/L"
                )

        status = unit_status.get(ion)
        if confirmed_value is not None:
            status = UNIT_CONFIRMED
        if status is None:
            status = UNIT_HEADER if raw_unit else UNIT_MISSING
        if status not in {
            UNIT_HEADER,
            UNIT_CONFIRMED,
            UNIT_MISSING,
            UNIT_ASSUMED,
            UNIT_UNSUPPORTED,
        }:
            raise ValueError(f"未知的单位状态 {status!r}（离子 {ion}）")
        if status == UNIT_CONFIRMED and confirmed_value is None:
            raise ValueError(
                f"{ion} 标记为 confirmed，但没有提供 unit_confirmed_values；"
                "确认状态必须同时保存确认值"
            )
        if status == UNIT_HEADER and not raw_unit:
            status = UNIT_MISSING
        if raw_unit and status == UNIT_HEADER:
            unit_match = extract_unit(raw_unit)
            if unit_match is not None and not unit_match.supported:
                status = UNIT_UNSUPPORTED
        confirmed_by = unit_confirmed_by.get(ion) if confirmed_value is not None else None
        confirmed_at = (
            confirmed_at_map.get(ion)
            if confirmed_value is not None
            else None
        ) or (processed_at if confirmed_value is not None else None)
        units[ion] = _unit_info(
            ion, raw_unit, status, confirmed_value, confirmed_by, confirmed_at
        )
        if status in (UNIT_MISSING, UNIT_ASSUMED, UNIT_UNSUPPORTED):
            message = {
                UNIT_MISSING: f"{ion} 没有单位（不默认 mg/L），确认前不得换算",
                UNIT_ASSUMED: f"{ion} 的单位是假定值 {raw_unit!r}，需用户确认",
                UNIT_UNSUPPORTED: f"{ion} 的单位 {raw_unit!r} 阶段1不支持，确认/换算前不得进入 CBE",
            }[status]
            issues.append(
                CleaningIssue(
                    issue_type={
                        UNIT_MISSING: "UNIT_MISSING",
                        UNIT_ASSUMED: "UNIT_ASSUMED",
                        UNIT_UNSUPPORTED: "UNIT_UNSUPPORTED",
                    }[status],
                    message=message,
                    ion=ion,
                    severity="error",
                    requires_confirmation=True,
                )
            )

    # ---- K+Na 合并列 ----
    combined_columns: list = []
    if mapping_report is not None:
        for item in getattr(mapping_report, "items", ()):
            if getattr(item, "field", None) == "Na_K" or getattr(item, "kind", None) == "ion_group":
                combined_columns.append(getattr(item, "original", ""))
                issues.append(
                    CleaningIssue(
                        issue_type="K_NA_COMBINED",
                        message=(
                            f"列 {getattr(item, 'original', '')!r} 是 K+Na 合并列："
                            "不得自动拆分为 K 和 Na，确认前不得进入 CBE"
                        ),
                        ion="Na_K",
                        severity="error",
                        requires_confirmation=True,
                    )
                )

    # ---- 重复样品编号（沿用阶段2a 的检测结果） ----
    for duplicate in getattr(traces, "duplicates", ()):
        issues.append(
            CleaningIssue(
                issue_type="DUPLICATE_SAMPLE_ID",
                message=duplicate.message,
                sample_id=duplicate.sample_id,
                ion=duplicate.ion,
                sheet=duplicate.sheet,
                cell_address="、".join(duplicate.conflicting_cells),
                trace_id=None,
                severity="error",
                requires_confirmation=True,
                related_trace_ids=tuple(duplicate.conflicting_trace_ids),
            )
        )

    # ---- 逐条 trace 清洗 ----
    for trace in trace_records:
        raw_text = "" if trace.raw_text is None else trace.raw_text
        unit = units.get(trace.ion, {})
        status = unit.get("status", UNIT_MISSING)
        effective_unit = unit.get("effective_unit")
        confirmed_value = unit.get("confirmed_value")
        confirmed_by = unit.get("confirmed_by")
        confirmed_at = unit.get("confirmed_at")
        requires_confirmation = status in (UNIT_MISSING, UNIT_ASSUMED, UNIT_UNSUPPORTED)
        is_formula = getattr(trace, "formula", None) is not None

        parsed_value: Optional[float] = trace.parsed_value
        analysis_value: Optional[float] = None
        bdl = detect_bdl(raw_text)
        is_bdl = False
        detection_limit: Optional[float] = None
        replacement: Optional[float] = None
        is_replacement = False
        value_type = _VALUE_TYPE_MEASURED
        issue_type: Optional[str] = None
        issue_detail = ""

        if is_formula:
            value_type = _VALUE_TYPE_FORMULA
            analysis_value = trace.parsed_value
            requires_confirmation = True
            issue_type = "FORMULA_DERIVED"
            issue_detail = "由公式派生，需用户确认依据"
        elif bdl.is_bdl:
            is_bdl = True
            detection_limit = bdl.detection_limit
            parsed_value = float("nan")
            replacement, reason = bdl_replacement_value(bdl, bdl_method)
            if replacement is None:
                analysis_value = None
                requires_confirmation = True
                issue_type = "UNPARSEABLE_BDL"
                issue_detail = reason
            else:
                analysis_value = replacement
                is_replacement = True
                value_type = _VALUE_TYPE_BDL
        elif trace.parse_status == "non_numeric":
            analysis_value = None
            value_type = "non_numeric"
            issue_type = "NON_NUMERIC_VALUE"
            issue_detail = f"无法解析为数值：{raw_text!r}（只标记，不修改）"
        elif trace.parse_status == "empty":
            analysis_value = None
            value_type = "empty"
            issue_type = "EMPTY_VALUE"
            issue_detail = "空值（只标记，不填补）"
        else:
            analysis_value = trace.parsed_value
            if analysis_value is not None and analysis_value < 0:
                issue_type = "NEGATIVE_VALUE"
                issue_detail = f"负值 {analysis_value!r}（只标记，不改为 0）"

        if issue_type:
            issues.append(
                CleaningIssue(
                    issue_type=issue_type,
                    message=issue_detail,
                    trace_id=trace.trace_id,
                    sample_id=trace.sample_id,
                    ion=trace.ion,
                    sheet=trace.sheet,
                    cell_address=trace.cell_address,
                    severity="error" if issue_type in ("FORMULA_DERIVED", "UNPARSEABLE_BDL") else "warning",
                    requires_confirmation=issue_type in ("FORMULA_DERIVED", "UNPARSEABLE_BDL"),
                )
            )

        records.append(
            CleaningRecord(
                trace_id=trace.trace_id,
                sample_id=trace.sample_id,
                ion=trace.ion,
                sheet=trace.sheet,
                cell_address=trace.cell_address,
                excel_row=trace.excel_row,
                excel_column_letter=trace.excel_column_letter,
                raw_text=raw_text,
                parsed_value=parsed_value,
                is_bdl=is_bdl,
                detection_limit=detection_limit,
                bdl_method=bdl_method if is_bdl else None,
                analysis_value=analysis_value,
                bdl_replacement_value=replacement,
                is_bdl_replacement=is_replacement,
                value_type=value_type,
                raw_unit=unit.get("raw_unit"),
                unit_status=status,
                unit_confirmed_value=confirmed_value,
                unit_confirmed_by=confirmed_by,
                unit_confirmed_at=confirmed_at,
                effective_unit=effective_unit,
                is_combined_k_na=trace.ion == "Na_K",
                requires_confirmation=requires_confirmation,
                issue_type=issue_type,
                issue_detail=issue_detail,
                batch_id=batch,
                processed_at=processed_at,
            )
        )

    # ---- 登记到 DetectionReport（不自动确认） ----
    if detection_report is not None:
        for issue in issues:
            if issue.requires_confirmation:
                detection_report.add(issue)

    return CleaningResult(
        records=tuple(records),
        issues=tuple(issues),
        units=units,
        bdl_method=bdl_method,
        batch_id=batch,
        combined_columns=tuple(combined_columns),
    )
